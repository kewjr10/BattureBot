import sys
sys.path.insert(0, r'C:\Users\kewjr\BattureBot')
import backtester as bt
import inspect

print(f'bt.MIN_SCORE exists:       {hasattr(bt, "MIN_SCORE")}')
print(f'bt.SWING_MIN_SCORE exists: {hasattr(bt, "SWING_MIN_SCORE")}')

src = inspect.getsource(bt._simulate_one)
gate_lines = [l.strip() for l in src.split('\n') if 'conf_score' in l and 'continue' in l]
print(f'Score+continue gate lines: {gate_lines}')

all_conf = [l.strip() for l in src.split('\n') if 'conf_score' in l]
print('All conf_score refs in _simulate_one:')
for l in all_conf:
    print(f'  {l}')

print(f'_simulate_one references MIN_SCORE: {"MIN_SCORE" in src}')
