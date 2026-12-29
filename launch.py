"""Start the loopback-only PostLens dashboard and open it in a browser."""
import webbrowser
from werkzeug.serving import make_server
from app import app

def start():
    try:
        server = make_server("127.0.0.1",5000,app)
    except (OSError,SystemExit):
        server = make_server("127.0.0.1",0,app)
    with server:
        address=f"http://127.0.0.1:{server.server_port}/outreach"
        print(f"Open {address} and keep this window open. Press Ctrl+C to stop.",flush=True)
        webbrowser.open(address)
        server.serve_forever()

if __name__=="__main__":
    start()
