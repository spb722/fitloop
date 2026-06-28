from dotenv import load_dotenv

load_dotenv()

from utils.logger import setup_logging
setup_logging()

from channel.telegram_in import run

if __name__ == "__main__":
    run()
