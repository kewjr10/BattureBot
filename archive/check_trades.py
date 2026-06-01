import config, requests
from datetime import date

h = {
    'APCA-API-KEY-ID': config.ALPACA_API_KEY,
    'APCA-API-SECRET-KEY': config.ALPACA_SECRET_KEY,
}
base = 'https://paper-api.alpaca.markets/v2'

orders = requests.get(f'{base}/orders', headers=h, params={'status': 'all', 'after': date.today().isoformat(), 'limit': 50}).json()
print(f'Orders today: {len(orders)}')
for o in orders[:10]:
    print(f'  {o["symbol"]} {o["side"]} {o["qty"]} - {o["status"]}')

acct = requests.get(f'{base}/account', headers=h).json()
print(f'Cash: ${float(acct["cash"]):.2f}  Equity: ${float(acct["equity"]):.2f}')
