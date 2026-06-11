"""
signal_sources — BattureBot external signal-source package.

NOTE on package location
------------------------
The bot's other external fetchers live in ``data_sources/`` (polymarket,
kpler_blog, reddit, crowdintel, ...). This ``signal_sources/`` package was
created per an explicit task spec for the Truth Social source. The two
package names are functionally equivalent; the inconsistency is intentional
only insofar as the spec demanded this path. New external fetchers should
prefer ``data_sources/`` for consistency unless there is a specific reason.
"""
