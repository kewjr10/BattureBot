"""
sentinel_sar.py — Sentinel-1 SAR change detection for the BattureBot macro
signal stack.

Synthetic Aperture Radar (SAR) sees through cloud and darkness, so a Sentinel-1
backscatter change between a pre-event and post-event overpass is an
all-weather, day/night confirmation that *something physically changed* on the
ground at a strategic location — new debris/rubble (backscatter spikes) or a
cleared/flattened surface (backscatter collapses). It is the satellite Tier-1
corroboration layer that sits behind a NASA FIRMS thermal anomaly: FIRMS says
"hot here," SAR says "and the structures here changed."

Pipeline
--------
1. OAuth2 password-grant against the Copernicus Data Space Ecosystem (CDSE).
2. Query the CDSE OData catalog for Sentinel-1 GRD scenes intersecting an AOI
   bbox within a date window.
3. Download + (optionally) crop a scene to the AOI.
4. Compute the per-pixel backscatter ratio (after/before, linear scale) and flag
   significant increases (>2.0) and decreases (<0.5).
5. ``check_location_change`` ties it together for a known strategic location.

Design constraints (see CLAUDE.md "Signal sources must be live at all times")
-----------------------------------------------------------------------------
- **Never blocks the macro loop.** SAR downloads are multi-hundred-MB; callers
  must invoke ``check_location_change`` from a background thread/task. This
  module never spawns work on import and every network call has a timeout.
- **Degrades gracefully.** Missing ``rasterio`` or missing CDSE credentials each
  return a structured ``{"status": "sar_unavailable", "reason": ...}`` rather
  than raising — a dead SAR layer must never crash the signal block.
- **Caches aggressively.** A token is reused until it nears expiry; a scene is
  never downloaded twice (cache by scene name under ``data/sar_cache/``).
"""

from __future__ import annotations

import datetime
import json
import logging
import math
import os
import re
import time
import zipfile
from typing import Dict, List, Optional, Tuple


def _safe_scene_name(scene_name: str) -> str:
    """Collapse an externally-supplied scene name to a path-safe token.

    ``scene_name`` originates from the CDSE OData API response (``Name`` field)
    and is interpolated into filesystem paths. Restricting it to an allowlist
    (and neutralizing parent-dir refs) prevents directory traversal out of
    ``SAR_CACHE_DIR``. Sentinel-1 scene IDs are alphanumeric plus ``_.-`` so
    this is lossless for real data.
    """
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", scene_name or "")
    cleaned = cleaned.replace("..", "_")          # kill parent-dir sequences
    cleaned = cleaned.lstrip(".")                 # no leading-dot tricks
    return cleaned or "scene"                     # never empty

logger = logging.getLogger(__name__)

# ── Optional dependencies ─────────────────────────────────────────────────
try:
    import requests
except Exception:  # pragma: no cover - requests is a hard dep elsewhere
    requests = None  # type: ignore

try:
    import numpy as np
except Exception:  # pragma: no cover
    np = None  # type: ignore

try:
    import rasterio
    from rasterio.windows import from_bounds as _rio_window_from_bounds
    _RASTERIO_AVAILABLE = True
except Exception:
    rasterio = None  # type: ignore
    _rio_window_from_bounds = None  # type: ignore
    _RASTERIO_AVAILABLE = False

# ── Credentials (read once; overridable in tests via monkeypatch) ──────────
try:
    import config
    COPERNICUS_USER = getattr(config, "COPERNICUS_USER", "") or ""
    COPERNICUS_PASS = getattr(config, "COPERNICUS_PASS", "") or ""
except Exception:  # pragma: no cover - config always importable in-repo
    COPERNICUS_USER = ""
    COPERNICUS_PASS = ""

# ── Endpoints / constants ──────────────────────────────────────────────────
TOKEN_URL = ("https://identity.dataspace.copernicus.eu/auth/realms/CDSE/"
             "protocol/openid-connect/token")
ODATA_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
OAUTH_CLIENT_ID = "cdse-public"  # CDSE public password-grant client

# Sentinel-1 A+B combined ground-track repeat cycle, in days.
S1_REPEAT_DAYS = 6

# Backscatter ratio thresholds (linear scale, after/before).
RATIO_INCREASE = 2.0   # new strong scatterers (debris, rubble, vehicles)
RATIO_DECREASE = 0.5   # surface flattened / cleared / inundated

# change_fraction -> interpretation buckets.
DAMAGE_FRACTION = 0.05      # > this -> structural_damage_possible
SIGNIFICANT_FRACTION = 0.01  # this..DAMAGE -> significant_change

# Pre/post event search windows (days).
PRE_EVENT_LOOKBACK_DAYS = 20
POST_EVENT_LOOKAHEAD_DAYS = 3

# Dashboard freshness threshold for the processed-results cache.
RESULTS_FRESH_SECONDS = 24 * 3600

_TOKEN_SAFETY_BUFFER = 60.0   # refresh this many seconds before real expiry
_HTTP_TIMEOUT = 30.0

# ── Paths ──────────────────────────────────────────────────────────────────
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_THIS_DIR)
SAR_CACHE_DIR = os.path.join(_REPO_ROOT, "data", "sar_cache")
RESULTS_CACHE_PATH = os.path.join(_REPO_ROOT, "data", "sar_results_cache.json")
LOCATIONS_PATH = os.path.join(_REPO_ROOT, "data", "strategic_locations.json")

# In-process OAuth token cache.
_TOKEN_CACHE: Dict[str, object] = {"token": None, "expires_at": 0.0}

# Detail of the most recent CDSE auth failure (e.g. the Keycloak
# ``error_description``), surfaced to logs and the dashboard health probe so an
# operator sees *why* auth failed. None when the last attempt succeeded.
_LAST_AUTH_ERROR: Optional[str] = None


# ── Signal-health integration ─────────────────────────────────────────────
def _update_health(status: str, error: Optional[str] = None) -> None:
    """Register SAR source health — local import so signal_health is optional."""
    try:
        import signal_health as _sh
        _sh.update_signal_health("sar", status, error)
    except Exception:
        pass  # signal_health unavailable — degrade silently


# ── Small indirections (so tests can pin the clock / probe availability) ────
def _now() -> float:
    return time.time()


def credentials_available() -> bool:
    """True when both CDSE credentials are populated."""
    return bool(COPERNICUS_USER) and bool(COPERNICUS_PASS)


def _auth_error_detail(resp) -> str:
    """Best-effort human-readable reason from a CDSE token error response.

    CDSE/Keycloak returns a JSON body like
    ``{"error": "invalid_grant", "error_description": "Account is not fully set
    up"}`` on a 4xx. Surfacing the ``error_description`` turns an opaque "auth
    failed" into an actionable diagnosis (bad credentials vs. an unresolved
    account required-action vs. a disabled grant). Falls back to a truncated raw
    body, then the bare status code."""
    status = getattr(resp, "status_code", "?")
    try:
        body = resp.json()
        desc = body.get("error_description") or body.get("error")
        if desc:
            return f"HTTP {status}: {desc}"
    except Exception:
        text = (getattr(resp, "text", "") or "").strip()
        if text:
            return f"HTTP {status}: {text[:200]}"
    return f"HTTP {status}"


def rasterio_available() -> bool:
    return bool(_RASTERIO_AVAILABLE)


# ─────────────────────────────────────────────────────────────────────────
# OAuth2
# ─────────────────────────────────────────────────────────────────────────
def _get_token(force: bool = False) -> Optional[str]:
    """
    Return a valid CDSE access token, fetching a new one only when the cached
    token is missing/expired (or ``force``). Returns None when credentials are
    unset, ``requests`` is unavailable, or the auth call fails — callers treat
    None as "SAR offline" and degrade gracefully.
    """
    global _LAST_AUTH_ERROR
    if not credentials_available() or requests is None:
        return None

    cached = _TOKEN_CACHE.get("token")
    expires_at = float(_TOKEN_CACHE.get("expires_at") or 0.0)
    if cached and not force and _now() < (expires_at - _TOKEN_SAFETY_BUFFER):
        return str(cached)

    try:
        resp = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "password",
                "client_id": OAUTH_CLIENT_ID,
                "username": COPERNICUS_USER,
                "password": COPERNICUS_PASS,
            },
            timeout=_HTTP_TIMEOUT,
        )
        if getattr(resp, "status_code", 500) >= 400:
            _LAST_AUTH_ERROR = _auth_error_detail(resp)
            logger.warning("sentinel_sar: CDSE auth failed (%s)", _LAST_AUTH_ERROR)
            return None
        payload = resp.json()
        token = payload.get("access_token")
        if not token:
            _LAST_AUTH_ERROR = "auth succeeded but returned no access_token"
            logger.warning("sentinel_sar: CDSE auth returned no access_token")
            return None
        expires_in = float(payload.get("expires_in", 600) or 600)
        _TOKEN_CACHE["token"] = token
        _TOKEN_CACHE["expires_at"] = _now() + expires_in
        _LAST_AUTH_ERROR = None
        return token
    except Exception as e:
        _LAST_AUTH_ERROR = f"auth request error: {e}"
        logger.warning("sentinel_sar: CDSE auth error: %s", e)
        return None


# ─────────────────────────────────────────────────────────────────────────
# Catalog query
# ─────────────────────────────────────────────────────────────────────────
def _bbox_polygon_wkt(bbox: Tuple[float, float, float, float]) -> str:
    """Closed WKT polygon ring from (west, south, east, north) for OData
    ``OData.CSC.Intersects``."""
    west, south, east, north = bbox
    return (f"POLYGON(({west} {south},{east} {south},{east} {north},"
            f"{west} {north},{west} {south}))")


def _attr(product: dict, name: str):
    for a in product.get("Attributes", []) or []:
        if a.get("Name") == name:
            return a.get("Value")
    return None


def query_scenes(bbox: Tuple[float, float, float, float],
                 date_start: str, date_end: str,
                 product_type: str = "GRD",
                 max_results: int = 5) -> List[Dict]:
    """
    Query the CDSE OData catalog for Sentinel-1 scenes of ``product_type``
    intersecting ``bbox`` (west, south, east, north) within
    ``[date_start, date_end]`` (ISO dates). Returns scene-metadata dicts sorted
    newest-first; empty on auth failure / no match / error.
    """
    token = _get_token()
    if token is None or requests is None:
        return []

    poly = _bbox_polygon_wkt(bbox)
    start = f"{date_start}T00:00:00.000Z"
    end = f"{date_end}T23:59:59.999Z"
    flt = (
        "Collection/Name eq 'SENTINEL-1' and "
        f"Attributes/OData.CSC.StringAttribute/any(att:att/Name eq 'productType' "
        f"and att/OData.CSC.StringAttribute/Value eq '{product_type}') and "
        f"OData.CSC.Intersects(area=geography'SRID=4326;{poly}') and "
        f"ContentDate/Start ge {start} and ContentDate/Start le {end}"
    )
    params = {
        "$filter": flt,
        "$orderby": "ContentDate/Start desc",
        "$top": max_results,
        "$expand": "Attributes",
    }
    try:
        resp = requests.get(ODATA_URL, params=params,
                            headers={"Authorization": f"Bearer {token}"},
                            timeout=_HTTP_TIMEOUT)
        if getattr(resp, "status_code", 500) >= 400:
            logger.warning("sentinel_sar: catalog query failed (HTTP %s)",
                           getattr(resp, "status_code", "?"))
            return []
        products = resp.json().get("value", []) or []
    except Exception as e:
        logger.warning("sentinel_sar: catalog query error: %s", e)
        return []

    scenes: List[Dict] = []
    for p in products:
        pid = p.get("Id")
        if not pid:
            continue
        scenes.append({
            "id": pid,
            "name": p.get("Name", ""),
            "date": (p.get("ContentDate", {}) or {}).get("Start", ""),
            "orbit_direction": _attr(p, "orbitDirection"),
            # SAR is cloud-independent; key present for a uniform scene shape.
            "cloud_cover": None,
            "download_url": f"{ODATA_URL}({pid})/$value",
        })
    scenes.sort(key=lambda s: s.get("date", ""), reverse=True)
    return scenes[:max_results]


# ─────────────────────────────────────────────────────────────────────────
# Download
# ─────────────────────────────────────────────────────────────────────────
def _find_measurement_tiff(extract_dir: str) -> Optional[str]:
    """Return the first GRD measurement GeoTIFF under an extracted .SAFE dir."""
    for root, _dirs, files in os.walk(extract_dir):
        for fn in files:
            if fn.lower().endswith((".tiff", ".tif")):
                return os.path.join(root, fn)
    return None


def download_scene(scene_id: str, scene_name: str,
                   bbox: Optional[Tuple[float, float, float, float]] = None
                   ) -> Optional[str]:
    """
    Download a Sentinel-1 scene to ``data/sar_cache/`` and return the path to an
    extracted (optionally AOI-cropped) GeoTIFF. Skips the download entirely when
    a cached GeoTIFF for ``scene_name`` already exists. Returns None on missing
    credentials / requests / download failure (never raises).
    """
    os.makedirs(SAR_CACHE_DIR, exist_ok=True)
    # scene_name is externally supplied (CDSE OData "Name") — sanitize before it
    # touches the filesystem to block path traversal out of SAR_CACHE_DIR.
    safe_name = _safe_scene_name(scene_name)
    cropped_path = os.path.join(SAR_CACHE_DIR, f"{safe_name}_aoi.tif")
    extract_dir = os.path.join(SAR_CACHE_DIR, safe_name)

    # Cache hit: cropped AOI tif, or a previously extracted measurement tif.
    if os.path.exists(cropped_path):
        return cropped_path
    if os.path.isdir(extract_dir):
        existing = _find_measurement_tiff(extract_dir)
        if existing:
            return _maybe_crop(existing, bbox, cropped_path)

    token = _get_token()
    if token is None or requests is None:
        logger.warning("sentinel_sar: cannot download %s — SAR offline", scene_name)
        return None

    zip_path = os.path.join(SAR_CACHE_DIR, f"{safe_name}.zip")
    url = f"{ODATA_URL}({scene_id})/$value"
    try:
        with requests.get(url, headers={"Authorization": f"Bearer {token}"},
                          timeout=_HTTP_TIMEOUT, stream=True) as resp:
            if getattr(resp, "status_code", 500) >= 400:
                logger.warning("sentinel_sar: download %s failed (HTTP %s)",
                               scene_name, getattr(resp, "status_code", "?"))
                return None
            with open(zip_path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    if chunk:
                        fh.write(chunk)
        with zipfile.ZipFile(zip_path) as zf:
            # Zip-Slip guard: reject members that resolve outside extract_dir.
            dest_root = os.path.realpath(extract_dir)
            for member in zf.namelist():
                target = os.path.realpath(os.path.join(extract_dir, member))
                if target != dest_root and not target.startswith(dest_root + os.sep):
                    raise ValueError(f"unsafe zip member escapes cache dir: {member!r}")
            zf.extractall(extract_dir)
    except Exception as e:
        logger.warning("sentinel_sar: download/extract %s error: %s", scene_name, e)
        return None
    finally:
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)  # raw zip is large; keep only the GeoTIFF
            except OSError:
                pass

    tiff = _find_measurement_tiff(extract_dir)
    if tiff is None:
        logger.warning("sentinel_sar: no measurement GeoTIFF in %s", scene_name)
        return None
    return _maybe_crop(tiff, bbox, cropped_path)


def _maybe_crop(tiff_path: str,
                bbox: Optional[Tuple[float, float, float, float]],
                out_path: str) -> str:
    """Crop ``tiff_path`` to ``bbox`` and write ``out_path``; return the crop on
    success, otherwise the original (cropping is a storage optimisation, never a
    correctness requirement)."""
    if bbox is None or not _RASTERIO_AVAILABLE:
        return tiff_path
    try:
        west, south, east, north = bbox
        with rasterio.open(tiff_path) as src:
            window = _rio_window_from_bounds(west, south, east, north,
                                             transform=src.transform)
            data = src.read(window=window)
            transform = src.window_transform(window)
            profile = src.profile.copy()
            profile.update({
                "height": data.shape[1],
                "width": data.shape[2],
                "transform": transform,
            })
            with rasterio.open(out_path, "w", **profile) as dst:
                dst.write(data)
        return out_path
    except Exception as e:
        logger.warning("sentinel_sar: crop failed (%s) — using full scene", e)
        return tiff_path


# ─────────────────────────────────────────────────────────────────────────
# Change detection
# ─────────────────────────────────────────────────────────────────────────
def _compute_change_stats(before, after) -> Dict:
    """
    Pure backscatter-ratio change statistics over two equally-shaped linear-scale
    arrays. Only pixels with positive, finite backscatter in *both* scenes count
    toward ``total_pixels`` (zero/no-data pixels are excluded so they cannot
    masquerade as change via division-by-zero).
    """
    before = np.asarray(before, dtype="float64")
    after = np.asarray(after, dtype="float64")
    valid = (np.isfinite(before) & np.isfinite(after) &
             (before > 0.0) & (after > 0.0))
    total = int(valid.sum())
    if total == 0:
        return {
            "changed_pixels": 0,
            "total_pixels": 0,
            "change_fraction": 0.0,
            "max_ratio": 0.0,
            "interpretation": "no_significant_change",
        }
    ratio = np.divide(after, before, out=np.ones_like(after), where=valid)
    changed = valid & ((ratio > RATIO_INCREASE) | (ratio < RATIO_DECREASE))
    changed_pixels = int(changed.sum())
    change_fraction = changed_pixels / total
    max_ratio = float(ratio[valid].max())

    if change_fraction > DAMAGE_FRACTION:
        interpretation = "structural_damage_possible"
    elif change_fraction >= SIGNIFICANT_FRACTION:
        interpretation = "significant_change"
    else:
        interpretation = "no_significant_change"

    return {
        "changed_pixels": changed_pixels,
        "total_pixels": total,
        "change_fraction": round(change_fraction, 6),
        "max_ratio": round(max_ratio, 4),
        "interpretation": interpretation,
    }


def _date_from_name(name: str) -> str:
    """Extract a YYYY-MM-DD date from a Sentinel-1 scene name/path (first
    ``YYYYMMDD`` token), or '' when none is present."""
    base = os.path.basename(name or "")
    import re
    m = re.search(r"(20\d{2})(\d{2})(\d{2})", base)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    return ""


def compute_change(before_path: str, after_path: str,
                   bbox: Tuple[float, float, float, float]) -> Dict:
    """
    Load two Sentinel-1 GeoTIFFs, crop both to ``bbox``, and compute the
    backscatter-ratio change statistics between them. Returns a structured
    ``sar_unavailable`` dict when rasterio is missing.
    """
    if not _RASTERIO_AVAILABLE:
        return {"status": "sar_unavailable", "reason": "rasterio not installed"}
    try:
        before = _read_aoi_band(before_path, bbox)
        after = _read_aoi_band(after_path, bbox)
        # Align shapes if overpasses differ by a pixel at the AOI edge.
        if before.shape != after.shape:
            h = min(before.shape[0], after.shape[0])
            w = min(before.shape[1], after.shape[1])
            before = before[:h, :w]
            after = after[:h, :w]
        stats = _compute_change_stats(before, after)
    except Exception as e:
        logger.warning("sentinel_sar: compute_change error: %s", e)
        return {"status": "sar_unavailable", "reason": f"read/compute error: {e}"}

    stats["before_date"] = _date_from_name(before_path)
    stats["after_date"] = _date_from_name(after_path)
    return stats


def _read_aoi_band(path: str, bbox: Tuple[float, float, float, float]):
    """Read band 1 of ``path`` cropped to ``bbox`` as a 2-D float array."""
    west, south, east, north = bbox
    with rasterio.open(path) as src:
        try:
            window = _rio_window_from_bounds(west, south, east, north,
                                             transform=src.transform)
            band = src.read(1, window=window)
            if band.size == 0:  # AOI fell outside the raster footprint
                band = src.read(1)
        except Exception:
            band = src.read(1)
    return band


# ─────────────────────────────────────────────────────────────────────────
# Geometry + overpass
# ─────────────────────────────────────────────────────────────────────────
def _bbox_from_point(lat: float, lon: float, radius_km: float
                     ) -> Tuple[float, float, float, float]:
    """Axis-aligned bbox (west, south, east, north) around a point. Longitude
    degrees are widened by 1/cos(lat) so the box stays ~square on the ground."""
    dlat = radius_km / 111.0
    coslat = max(math.cos(math.radians(lat)), 1e-6)
    dlon = radius_km / (111.0 * coslat)
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def _parse_date(date_str: str) -> datetime.date:
    """Parse an ISO date (date or datetime prefix) to a date."""
    return datetime.date.fromisoformat(str(date_str)[:10])


def _estimate_next_overpass(reference_date: str) -> str:
    """Estimate the next Sentinel-1 overpass as reference + 6-day repeat cycle."""
    d = _parse_date(reference_date)
    return (d + datetime.timedelta(days=S1_REPEAT_DAYS)).isoformat()


# ─────────────────────────────────────────────────────────────────────────
# Location lookup
# ─────────────────────────────────────────────────────────────────────────
def _lookup_location(location_id: str) -> Optional[Dict]:
    """Look up a strategic location by id from strategic_locations.json. Returns
    None when missing/unreadable (degrades to location_not_found upstream)."""
    try:
        with open(LOCATIONS_PATH, "r", encoding="utf-8") as f:
            raw = json.load(f)
        locations = raw.get("locations", []) if isinstance(raw, dict) else raw
        for loc in locations or []:
            if loc.get("id") == location_id:
                return loc
    except Exception as e:
        logger.warning("sentinel_sar: location lookup failed: %s", e)
    return None


# ─────────────────────────────────────────────────────────────────────────
# Main entry point
# ─────────────────────────────────────────────────────────────────────────
def check_location_change(location_id: str, event_date: str,
                          radius_km: float = 5.0) -> Dict:
    """
    Detect SAR backscatter change at a known strategic location around an event.

    Looks for a pre-event baseline scene (up to ``PRE_EVENT_LOOKBACK_DAYS``
    before ``event_date``) and a post-event scene (within
    ``POST_EVENT_LOOKAHEAD_DAYS`` after). Returns one of::

        {"status": "sar_unavailable", "reason": ...}
        {"status": "location_not_found", ...}
        {"status": "no_baseline", "message": ...}
        {"status": "awaiting_overpass", "next_overpass_estimate": ..., "message": ...}
        {"status": "ok", ...change-detection fields..., "location_id": ...}

    Heavy (downloads two scenes) — callers MUST run this off the macro loop.
    """
    if not _RASTERIO_AVAILABLE:
        _update_health("error", "rasterio not installed")
        return {"status": "sar_unavailable", "reason": "rasterio not installed"}
    if not credentials_available():
        _update_health("error", "credentials not configured")
        return {"status": "sar_unavailable", "reason": "credentials not configured"}

    loc = _lookup_location(location_id)
    if loc is None:
        return {"status": "location_not_found",
                "message": f"no strategic location with id '{location_id}'"}

    try:
        lat = float(loc["lat"])
        lon = float(loc["lon"])
    except (KeyError, TypeError, ValueError):
        return {"status": "location_not_found",
                "message": f"location '{location_id}' has no usable lat/lon"}

    bbox = _bbox_from_point(lat, lon, radius_km)
    event = _parse_date(event_date)
    pre_start = (event - datetime.timedelta(days=PRE_EVENT_LOOKBACK_DAYS)).isoformat()
    pre_end = event.isoformat()
    post_start = event.isoformat()
    post_end = (event + datetime.timedelta(days=POST_EVENT_LOOKAHEAD_DAYS)).isoformat()

    # Pre-event: most recent scene before the event (query returns desc).
    pre_scenes = query_scenes(bbox, pre_start, pre_end)
    if not pre_scenes:
        return {"status": "no_baseline",
                "location_id": location_id,
                "message": (f"no Sentinel-1 baseline scene in the "
                            f"{PRE_EVENT_LOOKBACK_DAYS}d before {event_date}")}
    pre = pre_scenes[0]

    # Post-event: earliest scene after the event (first overpass).
    post_scenes = query_scenes(bbox, post_start, post_end)
    post_scenes = [s for s in post_scenes if s.get("date", "") >= post_start]
    if not post_scenes:
        return {"status": "awaiting_overpass",
                "location_id": location_id,
                "next_overpass_estimate": _estimate_next_overpass(event_date),
                "message": (f"no post-event overpass within "
                            f"{POST_EVENT_LOOKAHEAD_DAYS}d of {event_date}; "
                            f"next pass ~{_estimate_next_overpass(event_date)}")}
    post = min(post_scenes, key=lambda s: s.get("date", ""))

    before_path = download_scene(pre["id"], pre["name"], bbox=bbox)
    after_path = download_scene(post["id"], post["name"], bbox=bbox)
    if not before_path or not after_path:
        _update_health("error", f"scene download failed for {location_id}")
        return {"status": "download_failed",
                "location_id": location_id,
                "message": "one or both scenes failed to download"}

    result = compute_change(before_path, after_path, bbox)
    if result.get("status") == "sar_unavailable":
        _update_health("error", result.get("reason", "compute_change failed"))
        return result
    result["status"] = "ok"
    result["location_id"] = location_id
    result["location_name"] = loc.get("name", location_id)
    result["event_date"] = str(event_date)
    result["pre_scene"] = pre["name"]
    result["post_scene"] = post["name"]
    _update_health("ok")
    return result


# ─────────────────────────────────────────────────────────────────────────
# Health (dashboard SignalHealth_SAR)
# ─────────────────────────────────────────────────────────────────────────
def health_status() -> Dict:
    """
    Lightweight health probe for the dashboard:

      error  — rasterio missing, credentials unset, or CDSE auth fails
      ok     — auth succeeds AND a processed-results cache exists < 24h old
      stale  — auth succeeds but the results cache is missing/older than 24h

    The auth probe reuses the cached token, so repeated dashboard builds within
    a token lifetime cost no extra network round-trips.
    """
    if not _RASTERIO_AVAILABLE:
        return {"status": "error", "reason": "rasterio not installed"}
    if not credentials_available():
        return {"status": "error", "reason": "credentials not configured"}
    if _get_token() is None:
        reason = "CDSE auth failed"
        if _LAST_AUTH_ERROR:
            reason = f"CDSE auth failed: {_LAST_AUTH_ERROR}"
        return {"status": "error", "reason": reason}

    try:
        age = _now() - os.path.getmtime(RESULTS_CACHE_PATH)
    except OSError:
        return {"status": "stale", "reason": "no results cache yet"}
    if age <= RESULTS_FRESH_SECONDS:
        return {"status": "ok", "reason": "auth ok, results fresh"}
    return {"status": "stale", "reason": "results cache older than 24h"}
