from src.main import create_app

from . import PORT

APP = create_app()

if __name__ == "__main__":
    APP.run(host="127.0.0.1", port=PORT)
