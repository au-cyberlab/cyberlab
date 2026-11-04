from pathlib import Path
import sys

if __name__ == "__main__":
    path = Path("./logs/notifs.txt")
    if not path.is_file():
        sys.exit(0)

    with open(path, "r") as f:
        for line in f.readlines():
            print(line)
