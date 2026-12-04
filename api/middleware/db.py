from functools import wraps

from flask import g

import models.database as _db


def with_db(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        g.db = _db.SessionLocal()
        try:
            return f(*args, **kwargs)
        except Exception:
            g.db.rollback()
            raise
        finally:
            g.db.close()
    return wrapper
