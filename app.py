import os
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy import Integer, String, Text, Boolean, DateTime, ForeignKey, Date
import pytz

# --- App setup ---
app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-insecure-change-in-production")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///readinglist.db")
app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
    "pool_recycle": 300,
    "pool_pre_ping": True,
}

# --- Database ---
class Base(DeclarativeBase):
    pass

db = SQLAlchemy(model_class=Base)
db.init_app(app)

# --- Models ---
class User(db.Model):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(pytz.utc))

    items = relationship("ReadingItem", back_populates="owner", cascade="all, delete-orphan")

class ReadingItem(db.Model):
    __tablename__ = "reading_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    author: Mapped[str] = mapped_column(String(150), nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=True)
    notes: Mapped[str] = mapped_column(Text, nullable=True)
    deadline: Mapped[datetime] = mapped_column(Date, nullable=True)
    completed: Mapped[bool] = mapped_column(Boolean, default=False)
    completed_at: Mapped[datetime] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(pytz.utc))
    user_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), nullable=False)

    owner = relationship("User", back_populates="items")

    def days_until_deadline(self):
        if self.deadline:
            return (self.deadline - datetime.now(pytz.utc).date()).days
        return None

    def is_overdue(self):
        if self.deadline and not self.completed:
            return (datetime.now(pytz.utc).date() > self.deadline)
        return False

# --- Create tables ---
with app.app_context():
    db.create_all()

# --- Demo user helper ---
def get_or_create_demo_user():
    demo = User.query.filter_by(username="demo").first()
    if not demo:
        demo = User(
            username="demo",
            email="demo@example.com",
            password_hash="pbkdf2:sha256:600000$changeme"  # placeholder, not used for real auth in demo
        )
        db.session.add(demo)
        db.session.commit()
    return demo

# --- Auth helper (simple session-based, no real passwords) ---
def get_current_user():
    user_id = request.cookies.get("user_id")
    if user_id:
        try:
            return User.query.get(int(user_id))
        except:
            return None
    return None

# --- Routes ---
@app.route("/")
def index():
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    sort_by = request.args.get("sort", "created")
    filter_status = request.args.get("filter", "all")

    query = ReadingItem.query.filter_by(user_id=user.id)

    if filter_status == "completed":
        query = query.filter_by(completed=True)
    elif filter_status == "pending":
        query = query.filter_by(completed=False)
    elif filter_status == "overdue":
        now = datetime.now(pytz.utc).date()
        query = query.filter(ReadingItem.deadline < now, ReadingItem.completed == False)

    if sort_by == "deadline":
        query = query.order_by(ReadingItem.deadline.asc().nullslast())
    elif sort_by == "title":
        query = query.order_by(ReadingItem.title.asc())
    else:
        query = query.order_by(ReadingItem.created_at.desc())

    items = query.all()

    # Get all users for the "friends" feed (simplified: show other users' items)
    other_users = User.query.filter(User.id != user.id).all()

    return render_template(
        "index.html",
        items=items,
        user=user,
        other_users=other_users,
        sort_by=sort_by,
        filter_status=filter_status,
        now=datetime.now(pytz.utc),
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        if username:
            user = User.query.filter_by(username=username).first()
            if not user:
                # Auto-create new users (demo-friendly)
                email = f"{username}@example.com"
                user = User(
                    username=username,
                    email=email,
                    password_hash="pbkdf2:sha256:600000$changeme"
                )
                db.session.add(user)
                db.session.commit()
            resp = redirect(url_for("index"))
            resp.set_cookie("user_id", str(user.id), max_age=60*60*24*30)
            flash("Welcome, {}!".format(user.username), "success")
            return resp
        flash("Please enter a username.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    resp = redirect(url_for("login"))
    resp.set_cookie("user_id", "", max_age=0)
    flash("Logged out.", "info")
    return resp


@app.route("/items/new", methods=["POST"])
def create_item():
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    title = request.form.get("title", "").strip()
    if not title:
        flash("Title is required.", "error")
        return redirect(url_for("index"))

    author = request.form.get("author", "").strip() or None
    url = request.form.get("url", "").strip() or None
    notes = request.form.get("notes", "").strip() or None
    deadline_str = request.form.get("deadline", "").strip()
    deadline = None
    if deadline_str:
        try:
            deadline = datetime.strptime(deadline_str, "%Y-%m-%d").date()
        except ValueError:
            flash("Invalid deadline format.", "error")
            return redirect(url_for("index"))

    item = ReadingItem(
        title=title,
        author=author,
        url=url,
        notes=notes,
        deadline=deadline,
        user_id=user.id,
    )
    db.session.add(item)
    db.session.commit()

    flash(f"Added '{title}' to your reading list!", "success")
    return redirect(url_for("index"))


@app.route("/items/<int:item_id>/toggle", methods=["POST"])
def toggle_item(item_id):
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    item = ReadingItem.query.get_or_404(item_id)
    if item.user_id != user.id:
        flash("That's not your item!", "error")
        return redirect(url_for("index"))

    item.completed = not item.completed
    item.completed_at = datetime.now(pytz.utc) if item.completed else None
    db.session.commit()

    status = "completed" if item.completed else "uncompleted"
    flash(f"'{item.title}' marked as {status}.", "info")
    return redirect(url_for("index"))


@app.route("/items/<int:item_id>/delete", methods=["POST"])
def delete_item(item_id):
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    item = ReadingItem.query.get_or_404(item_id)
    if item.user_id != user.id:
        flash("That's not your item!", "error")
        return redirect(url_for("index"))

    db.session.delete(item)
    db.session.commit()
    flash(f"'{item.title}' deleted.", "info")
    return redirect(url_for("index"))


@app.route("/items/<int:item_id>/edit", methods=["GET", "POST"])
def edit_item(item_id):
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    item = ReadingItem.query.get_or_404(item_id)
    if item.user_id != user.id:
        flash("That's not your item!", "error")
        return redirect(url_for("index"))

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        if not title:
            flash("Title is required.", "error")
            return render_template("edit.html", item=item)

        item.title = title
        item.author = request.form.get("author", "").strip() or None
        item.url = request.form.get("url", "").strip() or None
        item.notes = request.form.get("notes", "").strip() or None
        deadline_str = request.form.get("deadline", "").strip()
        item.deadline = None
        if deadline_str:
            try:
                item.deadline = datetime.strptime(deadline_str, "%Y-%m-%d").date()
            except ValueError:
                flash("Invalid deadline format.", "error")
                return render_template("edit.html", item=item)

        db.session.commit()
        flash(f"'{item.title}' updated.", "success")
        return redirect(url_for("index"))

    return render_template("edit.html", item=item)


@app.route("/nudge/<int:item_id>", methods=["POST"])
def nudge_item(item_id):
    """Creative feature: send a 'nudge' to the owner of an item.
       In real-time this would be a notification; here we just flash a message."""
    user = get_current_user()
    if not user:
        return redirect(url_for("login"))

    item = ReadingItem.query.get_or_404(item_id)
    if item.owner.username == user.username:
        flash("You can't nudge yourself! Pick a friend's item.", "error")
        return redirect(url_for("index"))

    flash(f"📣 Nudge sent to {item.owner.username} about '{item.title}' — they'll get moving!", "success")
    return redirect(url_for("index"))


# --- Run ---
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=True)
# adjust
# trying
