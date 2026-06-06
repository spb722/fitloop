# run.py
from dotenv import load_dotenv

load_dotenv()
from channel.telegram_in import run

if __name__ == "__main__":
    run()

