"""Creates the hub + database configs against the fake hub / fake Oracle, activates the DB and connects the hub."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lib import Api
a = Api(); a.login()
print('hub  ', a.call('POST', '/api/config/hub', {'hub_name': 'fakehub1', 'server_ip': '127.0.0.1', 'sender_port': 20010, 'receiver_port': 20020,
      'sender_username': 'SND', 'sender_password': 'pw1', 'receiver_username': 'RCV', 'receiver_password': 'pw2'}))
print('db   ', a.call('POST', '/api/config/db', {'config_name': 'fakeora', 'db_name': 'fake', 'db_server_ip': '10.1.2.3', 'db_port': 1521, 'db_username': 'MARKET', 'db_password': 'x'}))
print('act  ', a.call('POST', '/api/config/db/fakeora/activate'))
print('conn ', a.call('POST', '/api/sessions/create', {'hub_name': 'fakehub1'}))   # what the UI does (registers the session; /api/hub/connect does not)
