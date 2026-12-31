"""Demo accounts and sample books for trying the app on your own computer: python scripts/seed_demo.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine, upgrade_schema
from app.core.security import hash_password
from app.chat import model as _chat  # noqa: F401
from app.library.circulation import upgrade_library
from app.library.importing import bring_in
from app.users.model import User

# Anyone can read this password, so these accounts are only made in a local SQLite file
PASSWORD = "kitabdar-demo"
ACCOUNTS = {"demo_admin": True, "demo_member": False}
BOOKS = """Acc No,Title,Title in the other script,Author,Author in the other script,Subject,Call No,Publisher,Place,Year,Language,Price
1-2,بانگ درا,Bang-e-Dara,علامہ محمد اقبال,Allama Muhammad Iqbal,Urdu poetry,891.4391 IQB,شیخ غلام علی اینڈ سنز,Lahore,1924,Urdu,450
3,بال جبریل,Bal-e-Jibril,علامہ محمد اقبال,Allama Muhammad Iqbal,Urdu poetry,891.4391 IQB,تاج کمپنی,Lahore,1935,Urdu,400
4-5,دیوان غالب,Diwan-e-Ghalib,مرزا اسد اللہ خاں غالب,Mirza Asadullah Khan Ghalib,Urdu poetry,891.4391 GHA,,Lahore,1969,Urdu,500
6,آگ کا دریا,Aag Ka Darya,قرۃ العین حیدر,Qurratulain Hyder,Urdu novel,891.4393 HYD,سنگ میل پبلی کیشنز,Lahore,1959,Urdu,900
7-8,مراۃ العروس,Mirat-ul-Uroos,ڈپٹی نذیر احمد,Deputy Nazir Ahmad,Urdu novel,891.4393 NAZ,,Karachi,,Urdu,350
9,پیر کامل,Peer-e-Kamil,عمیرہ احمد,Umera Ahmed,Urdu novel,891.4393 UME,فیروز سنز,Lahore,2004,Urdu,800
10-12,Pride and Prejudice,,Jane Austen,,English novel,823.7 AUS,Penguin,London,1813,English,700
13,Oliver Twist,,Charles Dickens,,English novel,823.8 DIC,Penguin,London,1838,English,650
"""

if __name__ == "__main__":
    if engine.dialect.name != "sqlite":
        sys.exit("Demo accounts are only for a local SQLite database.")
    Base.metadata.create_all(engine)
    upgrade_schema()
    with SessionLocal() as db:
        for name, is_admin in ACCOUNTS.items():
            if not db.query(User).filter(User.username == name).first():
                db.add(User(username=name, email=f"{name}@example.com", hashed_password=hash_password(PASSWORD), is_admin=is_admin))
        db.commit()
        upgrade_library(db)
        done = bring_in(db, BOOKS.encode(), "books.csv", None, save=True)
    print(f"Ready. Added {done['new_titles']} titles. The accounts are {', '.join(ACCOUNTS)}; the password is in this file.")
