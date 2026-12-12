import argparse
from pathlib import Path
import sys
import webbrowser

from . import __version__
from .application import Application
from .server import make_server
from .runtime import dependencies


def main():
    parser = argparse.ArgumentParser(description="Portable Photo Review · local projects")
    parser.add_argument("--version", action="version", version=f"Photo Review {__version__}")
    parser.add_argument("--project", help="Open an existing project folder")
    parser.add_argument("--state-dir", help="Recent-project list location")
    parser.add_argument("--port", type=int, default=0, help="Loopback port; 0 chooses an available port")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    app_folder = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
    if getattr(sys, 'frozen', False):
        missing = [name for name, found in dependencies().items() if not found]
        if missing:
            raise SystemExit('Incomplete Photo Review ZIP: ' + ', '.join(missing) + '. Extract the complete ZIP again.')
    application = Application(args.state_dir or app_folder / "user-data", app_folder)
    server = None
    try:
        if args.project:
            application.open(args.project)
        server = make_server(application, args.port)
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Photo Review {__version__}: {url}", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        application.close()
        if server:
            server.server_close()


if __name__ == "__main__":
    main()
