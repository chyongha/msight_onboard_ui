"""
Backend: receives the UDP messages and pushes them to the UI over Socket.IO.

It also serves the built frontend (frontend/dist, made by `npm run build`) at
http://<host>:BACKEND_PORT/, so a computer without Node.js can run the whole UI.
During frontend development, the Vite dev server (npm run dev, port 3000) is used instead.
"""
import logging
import os

from flask import Flask, send_from_directory
from flask_socketio import SocketIO, emit

from core import config
from core.log import log
from collision.intersections import list_intersections
from network.udp_listener import start_ica_listener, start_rsa_listener, start_sdsm_listener, start_ego_listener

_FRONTEND_DIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'frontend', 'dist')

app = Flask(__name__, static_folder=None)
socketio = SocketIO(app, cors_allowed_origins=config.FRONTEND_ORIGIN) # main thread - tells flask to accept socketio connection from frontend

_INTERSECTIONS = list_intersections()


@socketio.on('connect')
def _send_intersections():
    """Each newly connected UI gets the list for its "go to intersection" menu."""
    emit('intersections', _INTERSECTIONS)

@app.route('/')
@app.route('/<path:path>')
def _frontend(path='index.html'):
    """The built UI. Unknown paths get index.html, like any single-page app."""
    if not os.path.isfile(os.path.join(_FRONTEND_DIST, 'index.html')):
        return ('The frontend is not built. Run `npm run build` in frontend/, '
                'or use the dev server (npm run dev, port 3000).'), 404
    if not os.path.isfile(os.path.join(_FRONTEND_DIST, path)):
        path = 'index.html'
    return send_from_directory(_FRONTEND_DIST, path)


if __name__ == '__main__':
    # start listening for UDP packets on background threads
    start_ica_listener(socketio, port=config.UDP_ICA_PORT) # background thread 1 - ica
    start_rsa_listener(socketio, port=config.UDP_RSA_PORT) # background thread 2 - rsa
    start_sdsm_listener(socketio, port=config.UDP_SDSM_PORT) # background thread 3 - sdsm
    start_ego_listener(socketio, port=config.EGO_UDP_PORT) # background thread 4 - vehicle gps location 

    log(f'Backend running at http://{config.HOST}:{config.PORT}  (UI: http://localhost:{config.PORT})')
    # The web server (Werkzeug) logs a line per HTTP request ("127.0.0.1 - - [...] GET /socket.io/...");
    # a Socket.IO client that polls makes several a second. Off unless DEBUG_HTTP=1; its errors still show
    if not config.DEBUG_HTTP:
        logging.getLogger('werkzeug').setLevel(logging.ERROR)
    socketio.run(app, host=config.HOST, port=config.PORT, allow_unsafe_werkzeug=True)  # main thread running forever