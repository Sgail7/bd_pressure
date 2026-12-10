"""Test-only Moonraker runner mounting project static assets on loopback."""
import os
from pathlib import Path
from moonraker.components import application
from moonraker.server import main
from tornado.web import StaticFileHandler

original = application.MoonrakerApp.listen


def listen(self, host, port, ssl_port):
    assert host == '127.0.0.1', 'virtual fixture must stay on loopback'
    for name in ('bdpressure', 'kapat'):
        directory = Path(os.environ['BDP_TEST_WEB']) / name
        if (directory / 'index.html').is_file():
            self.mutable_router.add_handler(f'/{name}/(.*)', StaticFileHandler,
                                            {'path': str(directory), 'default_filename': 'index.html'})
    return original(self, host, port, ssl_port)


application.MoonrakerApp.listen = listen
main()
