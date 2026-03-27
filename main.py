import math
import requests
from flask import Flask, request, jsonify
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///books.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
CORS(app)

db = SQLAlchemy(app)

OPEN_LIBRARY_HEADERS = {
    "User-Agent": "KitabKhaana/1.0 (eehab.saadat@gmail.com)"
}


class Book(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(512), nullable=False)
    authors = db.Column(db.String(512), default="")
    isbn = db.Column(db.String(20), unique=True, nullable=False)
    cover_url = db.Column(db.String(1024), default="")
    publish_date = db.Column(db.String(64), default="")
    publishers = db.Column(db.String(512), default="")
    number_of_pages = db.Column(db.Integer, default=0)
    dewey_decimal = db.Column(db.String(64), default="")
    room = db.Column(db.String(128), default="")
    shelf = db.Column(db.String(128), default="")
    box = db.Column(db.String(128), default="")
    status = db.Column(db.String(32), default="owned")

    def to_dict(self):
        return {
            "id": self.id,
            "title": self.title,
            "authors": self.authors,
            "isbn": self.isbn,
            "cover_url": self.cover_url,
            "publish_date": self.publish_date,
            "publishers": self.publishers,
            "number_of_pages": self.number_of_pages,
            "dewey_decimal": self.dewey_decimal,
            "room": self.room,
            "shelf": self.shelf,
            "box": self.box,
            "status": self.status,
        }


with app.app_context():
    db.create_all()


# ---------------------------------------------------------------------------
# Open Library helpers
# ---------------------------------------------------------------------------

def _fetch_dewey_from_work(work_key: str) -> str:
    """Follow the work key to try to get Dewey from the works endpoint."""
    try:
        resp = requests.get(
            f"https://openlibrary.org{work_key}.json",
            headers=OPEN_LIBRARY_HEADERS,
            timeout=6,
        )
        if resp.ok:
            work = resp.json()
            ddc = work.get("dewey_decimal_class") or work.get("dewey_number")
            if ddc and isinstance(ddc, list) and len(ddc):
                return ddc[0]
    except Exception:
        pass
    return ""


def _lookup_isbn(isbn: str) -> dict | None:
    """Fetch book metadata + best-effort Dewey from Open Library."""
    url = f"https://openlibrary.org/api/books?bibkeys=ISBN:{isbn}&format=json&jscmd=data"
    try:
        resp = requests.get(url, headers=OPEN_LIBRARY_HEADERS, timeout=8)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException:
        return None

    key = f"ISBN:{isbn}"
    if key not in data:
        return None

    book = data[key]
    authors = ", ".join(a.get("name", "") for a in book.get("authors", []))
    publishers = ", ".join(p.get("name", "") for p in book.get("publishers", []))
    cover = book.get("cover", {}).get("large") or book.get("cover", {}).get("medium", "")

    dewey = ""
    classifications = book.get("classifications", {})
    ddc = classifications.get("dewey_decimal_class") or classifications.get("dewey_number")
    if ddc and isinstance(ddc, list) and len(ddc):
        dewey = ddc[0]

    if not dewey:
        identifiers = book.get("identifiers", {})
        ol_editions = identifiers.get("openlibrary", [])
        if ol_editions:
            try:
                edition_resp = requests.get(
                    f"https://openlibrary.org/books/{ol_editions[0]}.json",
                    headers=OPEN_LIBRARY_HEADERS,
                    timeout=6,
                )
                if edition_resp.ok:
                    edition = edition_resp.json()
                    ddc2 = edition.get("dewey_decimal_class")
                    if ddc2 and isinstance(ddc2, list) and len(ddc2):
                        dewey = ddc2[0]
                    if not dewey:
                        works = edition.get("works", [])
                        if works:
                            dewey = _fetch_dewey_from_work(works[0].get("key", ""))
            except Exception:
                pass

    return {
        "title": book.get("title", ""),
        "authors": authors,
        "isbn": isbn,
        "cover_url": cover,
        "publish_date": book.get("publish_date", ""),
        "publishers": publishers,
        "number_of_pages": book.get("number_of_pages", 0) or 0,
        "dewey_decimal": dewey,
    }


# ---------------------------------------------------------------------------
# API routes
# ---------------------------------------------------------------------------

VALID_STATUSES = {"owned", "lent_out", "reading"}


@app.get("/api/isbn/<isbn>")
def isbn_lookup(isbn: str):
    isbn = isbn.strip()
    if not isbn.isdigit() or len(isbn) not in (10, 13):
        return jsonify({"error": "ISBN must be a 10 or 13-digit number."}), 400
    result = _lookup_isbn(isbn)
    if result is None:
        return jsonify({"error": "Book not found on Open Library."}), 404
    return jsonify(result)


@app.get("/api/books")
def list_books():
    q = request.args.get("q", "").strip()
    try:
        page = max(int(request.args.get("page", 1)), 1)
        page_size = min(max(int(request.args.get("page_size", 12)), 1), 100)
    except (ValueError, TypeError):
        return jsonify({"error": "Invalid pagination parameters."}), 400

    query = Book.query
    if q:
        like = f"%{q}%"
        query = query.filter(
            db.or_(
                Book.title.ilike(like),
                Book.authors.ilike(like),
                Book.isbn.ilike(like),
            )
        )
    total = query.count()
    total_pages = max(math.ceil(total / page_size), 1)
    books = query.order_by(Book.id.desc()).offset((page - 1) * page_size).limit(page_size).all()

    return jsonify({
        "books": [b.to_dict() for b in books],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
    })


@app.get("/api/books/<int:book_id>")
def get_book(book_id: int):
    book = db.session.get(Book, book_id)
    if not book:
        return jsonify({"error": "Book not found."}), 404
    return jsonify(book.to_dict())


@app.post("/api/books")
def create_book():
    data = request.get_json(silent=True) or {}
    isbn = (data.get("isbn") or "").strip()
    title = (data.get("title") or "").strip()
    if not isbn or not title:
        return jsonify({"error": "isbn and title are required."}), 400

    if Book.query.filter_by(isbn=isbn).first():
        return jsonify({"error": "A book with this ISBN already exists."}), 409

    status = (data.get("status") or "owned").strip().lower()
    if status not in VALID_STATUSES:
        status = "owned"

    book = Book(
        title=title,
        authors=data.get("authors", ""),
        isbn=isbn,
        cover_url=data.get("cover_url", ""),
        publish_date=data.get("publish_date", ""),
        publishers=data.get("publishers", ""),
        number_of_pages=data.get("number_of_pages", 0) or 0,
        dewey_decimal=data.get("dewey_decimal", ""),
        room=data.get("room", ""),
        shelf=data.get("shelf", ""),
        box=data.get("box", ""),
        status=status,
    )
    db.session.add(book)
    db.session.commit()
    return jsonify(book.to_dict()), 201


@app.patch("/api/books/<int:book_id>")
def update_book(book_id: int):
    book = db.session.get(Book, book_id)
    if not book:
        return jsonify({"error": "Book not found."}), 404

    data = request.get_json(silent=True) or {}
    for field in ("title", "authors", "isbn", "cover_url", "publish_date",
                  "publishers", "dewey_decimal", "room", "shelf", "box"):
        if field in data:
            setattr(book, field, data[field])

    if "number_of_pages" in data:
        book.number_of_pages = data["number_of_pages"] or 0

    if "status" in data:
        status = (data["status"] or "owned").strip().lower()
        if status in VALID_STATUSES:
            book.status = status

    db.session.commit()
    return jsonify(book.to_dict())


@app.delete("/api/books/<int:book_id>")
def delete_book(book_id: int):
    book = db.session.get(Book, book_id)
    if not book:
        return jsonify({"error": "Book not found."}), 404
    db.session.delete(book)
    db.session.commit()
    return "", 204


if __name__ == "__main__":
    app.run(debug=True, port=5000)
