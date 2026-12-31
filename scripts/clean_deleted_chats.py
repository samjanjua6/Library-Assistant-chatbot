"""
Remove uploaded files, and their indexed text, that belong to chats deleted before the app did this itself.

Without --delete it only shows what it would remove. Stop the web app first, because two programs
cannot use the search index at the same time:

    docker compose stop web
    docker compose run --rm web python scripts/clean_deleted_chats.py
    docker compose run --rm web python scripts/clean_deleted_chats.py --delete
    docker compose start web
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.chat.model import ChatSession
from app.core.database import SessionLocal
from app.library import model as _library_model  # noqa: F401  (completes the User model)
from app.library import rag
from app.users import model as _users_model  # noqa: F401


def main(delete: bool) -> None:
    with SessionLocal() as db:
        chats = {chat_id for chat_id, in db.query(ChatSession.id)}
    if not chats:
        print("The database has no chats at all. Is it the right one? Nothing was removed.")
        return

    indexed = rag.indexed_sessions() - chats
    folders = [
        folder for folder in rag.SESSION_UPLOADS_DIR.glob("user_*/session_*")
        if folder.name.removeprefix("session_").isdecimal()
        and int(folder.name.removeprefix("session_")) not in chats
    ]
    for session_id in sorted(indexed):
        print(f"Indexed text of deleted chat {session_id}")
        if delete:
            rag.delete_session_chunks(session_id)
    for folder in folders:
        print(f"{sum(path.is_file() for path in folder.rglob('*'))} file(s) in {folder}")
        if delete:
            shutil.rmtree(folder)

    if not indexed and not folders:
        print("Nothing to remove.")
    else:
        print("Removed." if delete else "Nothing was removed yet. Add --delete to remove these.")


if __name__ == "__main__":
    main("--delete" in sys.argv[1:])
