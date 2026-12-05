import os, io, csv, base64, secrets, re
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, Response, send_from_directory
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text
from PIL import Image, ImageEnhance, ImageOps, UnidentifiedImageError
import pytesseract
import requests

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "change-this-secret-before-deploying")
db_url = os.getenv("DATABASE_URL", "sqlite:///black_label.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)
app.config.update(
    SQLALCHEMY_DATABASE_URI=db_url,
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    MAX_CONTENT_LENGTH=18 * 1024 * 1024,
)
PAWN_SHOP_ITEMS_DIR = os.path.join(app.root_path, "pawn shop items")
CATALOGUE_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
db = SQLAlchemy(app)

class Item(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    cost = db.Column(db.Numeric(12, 2), nullable=False)
    markup = db.Column(db.Numeric(7, 2), nullable=False, default=Decimal("25"))
    quantity = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    image = db.Column(db.LargeBinary)
    confidence = db.Column(db.Float)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    @property
    def profit(self):
        return (self.cost * self.markup / Decimal("100")).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    @property
    def selling(self):
        return (self.cost + self.profit).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)

with app.app_context():
    db.create_all()
    item_columns = {column["name"] for column in inspect(db.engine).get_columns("item")}
    if "quantity" not in item_columns:
        alter = "ALTER TABLE item ADD COLUMN quantity INTEGER NOT NULL DEFAULT 1"
        if db.engine.dialect.name == "postgresql":
            alter = "ALTER TABLE item ADD COLUMN IF NOT EXISTS quantity INTEGER NOT NULL DEFAULT 1"
        with db.engine.begin() as connection:
            connection.execute(text(alter))

def logged_in():
    return not os.getenv("ADMIN_PASSWORD") or session.get("authenticated") is True

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not logged_in():
            return redirect(url_for("login", next=request.path))
        return fn(*args, **kwargs)
    return wrapped

@app.context_processor
def inject_globals():
    return {"business_name": "Black Label Apparel", "currency": os.getenv("CURRENCY_SYMBOL", "$"),
            "login_enabled": bool(os.getenv("ADMIN_PASSWORD")), "authenticated": logged_in()}

@app.route("/login", methods=["GET", "POST"])
def login():
    if not os.getenv("ADMIN_PASSWORD"):
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        if secrets.compare_digest(request.form.get("password", ""), os.getenv("ADMIN_PASSWORD", "")):
            session["authenticated"] = True
            return redirect(request.args.get("next") or url_for("dashboard"))
        flash("That password wasn't correct.", "error")
    return render_template("login.html")

@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/")
@login_required
def dashboard():
    items = Item.query.order_by(Item.created_at.desc()).limit(6).all()
    all_items = Item.query.all()
    total_cost = sum((i.cost * i.quantity for i in all_items), Decimal("0"))
    total_sell = sum((i.selling * i.quantity for i in all_items), Decimal("0"))
    return render_template("dashboard.html", items=items,
                           count=sum(i.quantity for i in all_items),
                           total_cost=total_cost, total_sell=total_sell,
                           potential_profit=total_sell-total_cost)

@app.route("/snipper")
@login_required
def snipper():
    return render_template("snipper.html")

@app.route("/api/repository-photos")
@login_required
def repository_photos():
    try:
        with os.scandir(PAWN_SHOP_ITEMS_DIR) as entries:
            filenames = sorted(
                entry.name for entry in entries
                if entry.is_file(follow_symlinks=False)
                and os.path.splitext(entry.name)[1].lower() in CATALOGUE_IMAGE_EXTENSIONS
            )
    except FileNotFoundError:
        return jsonify(error="The Pawn Shop Items folder is not available in this deployment."), 404
    if not filenames:
        return jsonify(error="No supported photos were found in the Pawn Shop Items folder."), 404
    return jsonify(photos=[
        {"name": filename, "url": url_for("repository_photo", filename=filename)}
        for filename in filenames
    ])

@app.route("/api/repository-photos/<path:filename>")
@login_required
def repository_photo(filename):
    if os.path.splitext(filename)[1].lower() not in CATALOGUE_IMAGE_EXTENSIONS:
        return jsonify(error="Unsupported photo type."), 404
    return send_from_directory(PAWN_SHOP_ITEMS_DIR, filename)

def _read_ocr_tokens(image):
    scale = max(1, min(4, 1800 / max(image.size)))
    width = max(1, round(image.width * scale))
    height = max(1, round(image.height * scale))
    prepared = ImageOps.autocontrast(ImageOps.grayscale(image))
    prepared = ImageEnhance.Contrast(prepared).enhance(1.5)
    if (width, height) != image.size:
        prepared = prepared.resize((width, height), Image.Resampling.LANCZOS)
    scale_x = width / image.width
    scale_y = height / image.height
    data = pytesseract.image_to_data(
        prepared,
        config="--psm 11",
        output_type=pytesseract.Output.DICT,
    )
    tokens = []
    for index, text_value in enumerate(data["text"]):
        text_value = text_value.strip()
        if not text_value:
            continue
        try:
            confidence = float(data["conf"][index])
            if confidence < 0:
                continue
            x = int(float(data["left"][index]) / scale_x)
            y = int(float(data["top"][index]) / scale_y)
            token_width = max(1, int(float(data["width"][index]) / scale_x))
            token_height = max(1, int(float(data["height"][index]) / scale_y))
        except (ValueError, TypeError, IndexError):
            continue
        tokens.append({
            "text": text_value,
            "x": x,
            "y": y,
            "width": token_width,
            "height": token_height,
            "confidence": confidence,
        })
    return tokens

def _read_prices(tokens):
    prices = []
    consumed = set()
    numeric_pattern = re.compile(r"[0-9][0-9,]*(?:\.[0-9]{1,2})?")
    for index, token in enumerate(tokens):
        if index in consumed:
            continue
        text_value = re.sub(r"\s+", "", token["text"])
        match = re.fullmatch(r"\$([0-9][0-9,]*(?:\.[0-9]{1,2})?)", text_value)
        amount_text = match.group(1) if match else None
        right_token = None
        if text_value == "$":
            nearby = []
            for candidate_index, candidate in enumerate(tokens):
                if candidate_index == index or candidate_index in consumed:
                    continue
                candidate_text = re.sub(r"\s+", "", candidate["text"])
                if not numeric_pattern.fullmatch(candidate_text):
                    continue
                gap = candidate["x"] - (token["x"] + token["width"])
                vertical_gap = abs(
                    (candidate["y"] + candidate["height"] / 2)
                    - (token["y"] + token["height"] / 2)
                )
                if -2 <= gap <= max(8, token["height"] * 1.5) and vertical_gap <= max(
                    4, token["height"]
                ):
                    nearby.append((gap, candidate_index, candidate_text))
            if nearby:
                _, candidate_index, amount_text = min(nearby)
                right_token = tokens[candidate_index]
                consumed.add(candidate_index)
        if not amount_text:
            continue
        try:
            cost = Decimal(amount_text.replace(",", ""))
        except InvalidOperation:
            continue
        if cost <= 0 or cost > Decimal("999999999"):
            continue
        if right_token:
            left = min(token["x"], right_token["x"])
            top = min(token["y"], right_token["y"])
            right = max(token["x"] + token["width"], right_token["x"] + right_token["width"])
            bottom = max(token["y"] + token["height"], right_token["y"] + right_token["height"])
            confidence = min(token["confidence"], right_token["confidence"])
        else:
            left, top = token["x"], token["y"]
            right = left + token["width"]
            bottom = top + token["height"]
            confidence = token["confidence"]
        prices.append({
            "cost": cost,
            "x": (left + right) / 2,
            "y": (top + bottom) / 2,
            "confidence": confidence,
        })
    return prices

def _cluster_centers(values, tolerance):
    groups = []
    for value in sorted(values):
        if not groups or value - sum(groups[-1]) / len(groups[-1]) > tolerance:
            groups.append([value])
        else:
            groups[-1].append(value)
    return [sum(group) / len(group) for group in groups]

def _card_name(tokens, bounds):
    x1, y1, x2, y2 = bounds
    card_height = y2 - y1
    words = []
    for token in tokens:
        center_x = token["x"] + token["width"] / 2
        center_y = token["y"] + token["height"] / 2
        if not (x1 <= center_x < x2 and y1 <= center_y < y1 + card_height * 0.68):
            continue
        word = re.sub(r"[^A-Za-z0-9'-]", "", token["text"])
        if len(word) < 2 or not re.search(r"[A-Za-z]", word):
            continue
        if word.casefold() in {"open", "store"}:
            continue
        words.append((token["y"], token["x"], word))
    words.sort()
    name = " ".join(dict.fromkeys(word for _, _, word in words[:4]))
    return name[:200]

def _image_fingerprint(image):
    small = ImageOps.grayscale(image).resize((9, 8), Image.Resampling.LANCZOS)
    pixels = list(small.getdata())
    fingerprint = 0
    for y in range(8):
        for x in range(8):
            fingerprint = (fingerprint << 1) | int(
                pixels[y * 9 + x] > pixels[y * 9 + x + 1]
            )
    return f"{fingerprint:016x}"

def _catalogue_items(image):
    tokens = _read_ocr_tokens(image)
    prices = _read_prices(tokens)
    if not prices:
        return []

    column_centers = _cluster_centers(
        [price["x"] for price in prices], max(8, image.width * 0.04)
    )
    row_centers = _cluster_centers(
        [price["y"] for price in prices], max(8, image.height * 0.04)
    )
    x_edges = [0] + [
        int((left + right) / 2)
        for left, right in zip(column_centers, column_centers[1:])
    ] + [image.width]
    y_edges = [0] + [
        int((top + bottom) / 2)
        for top, bottom in zip(row_centers, row_centers[1:])
    ] + [image.height]

    results = {}
    for price in prices:
        column = min(range(len(column_centers)), key=lambda index: abs(column_centers[index] - price["x"]))
        row = min(range(len(row_centers)), key=lambda index: abs(row_centers[index] - price["y"]))
        x1, x2 = x_edges[column], x_edges[column + 1]
        y1, y2 = y_edges[row], y_edges[row + 1]
        if x2 - x1 < 8 or y2 - y1 < 8:
            continue
        card = image.crop((x1, y1, x2, y2))
        art = card.crop((
            int(card.width * 0.12),
            int(card.height * 0.08),
            max(1, int(card.width * 0.88)),
            max(1, int(card.height * 0.72)),
        ))
        name = _card_name(tokens, (x1, y1, x2, y2))
        if not name:
            name = f"Unidentified item {_image_fingerprint(art)[:8]}"
        item_image = card.crop((0, 0, card.width, max(1, int(card.height * 0.78))))
        output = io.BytesIO()
        item_image.save(output, format="JPEG", quality=88)
        key = (" ".join(name.casefold().split()), price["cost"])
        if key in results:
            results[key]["quantity"] += 1
        else:
            results[key] = {
                "name": name,
                "cost": format(price["cost"], "f"),
                "markup": "25",
                "quantity": 1,
                "confidence": round(max(0, min(100, price["confidence"])) / 100, 2),
                "image": base64.b64encode(output.getvalue()).decode(),
            }
    return list(results.values())

@app.route("/api/scan", methods=["POST"])
@login_required
def scan():
    f = request.files.get("image")
    if not f:
        return jsonify(error="Choose a catalogue image first."), 400
    try:
        image = Image.open(f.stream).convert("RGB")
        return jsonify(items=_catalogue_items(image))
    except pytesseract.TesseractNotFoundError:
        app.logger.exception("Tesseract OCR executable was not found")
        return jsonify(error="The local OCR engine is unavailable. Install Tesseract OCR and make sure it is on PATH."), 503
    except pytesseract.TesseractError as e:
        app.logger.exception("Tesseract OCR failed")
        return jsonify(error=f"Local OCR failed: {e}"), 500
    except (UnidentifiedImageError, OSError) as e:
        return jsonify(error=f"Could not scan that image: {e}"), 400
    except Exception:
        app.logger.exception("Unexpected local OCR scan failure")
        return jsonify(error="Local OCR scan failed due to an internal error."), 500

@app.route("/items")
@login_required
def items():
    q=request.args.get("q","").strip()
    query=Item.query
    if q: query=query.filter(Item.name.ilike(f"%{q}%"))
    rows=query.order_by(Item.created_at.desc()).all()
    return render_template("items.html", items=rows, q=q)

def parse_item(data):
    name=str(data.get("name","")).strip()[:200]
    cost=Decimal(str(data.get("cost","")))
    markup=Decimal(str(data.get("markup","25")))
    try:
        quantity=int(data.get("quantity","1"))
    except (TypeError,ValueError):
        raise ValueError("Enter a whole-number quantity greater than zero.")
    if not name: raise ValueError("Enter an item name.")
    if cost <= 0 or markup < 0 or cost > Decimal("999999999"): raise ValueError("Enter a valid cost greater than zero and a non-negative markup.")
    if quantity < 1 or quantity > 1000000: raise ValueError("Quantity must be between 1 and 1,000,000.")
    return name,cost,markup,quantity

@app.post("/api/items")
@login_required
def create_item():
    try:
        name,cost,markup,quantity=parse_item(request.form)
        image=None
        if request.form.get("image"):
            image=base64.b64decode(request.form["image"])
            if len(image)>5*1024*1024: raise ValueError("Item image is too large.")
        item=Item.query.filter(
            db.func.lower(Item.name)==name.lower(),
            Item.cost==cost,
            Item.markup==markup,
        ).first()
        merged=bool(item)
        if item:
            if item.quantity + quantity > 1000000:
                raise ValueError("Combined quantity cannot exceed 1,000,000.")
            item.quantity += quantity
            if image and not item.image:
                item.image=image
        else:
            item=Item(name=name,cost=cost,markup=markup,quantity=quantity,image=image)
            db.session.add(item)
        db.session.commit()
        return jsonify(ok=True,id=item.id,quantity=item.quantity,merged=merged)
    except Exception as e:
        return jsonify(error=str(e)),400

@app.route("/items/<int:item_id>/edit",methods=["GET","POST"])
@login_required
def edit_item(item_id):
    item=Item.query.get_or_404(item_id)
    if request.method=="POST":
        try:
            item.name,item.cost,item.markup,item.quantity=parse_item(request.form)
            db.session.commit(); flash("Item updated.","success")
            return redirect(url_for("items"))
        except Exception as e: flash(str(e),"error")
    return render_template("edit_item.html",item=item)

@app.post("/items/<int:item_id>/delete")
@login_required
def delete_item(item_id):
    item=Item.query.get_or_404(item_id); db.session.delete(item); db.session.commit()
    flash("Item deleted.","success")
    return redirect(url_for("items"))

@app.get("/image/<int:item_id>")
@login_required
def item_image(item_id):
    item=Item.query.get_or_404(item_id)
    if not item.image: return "",404
    return Response(item.image,mimetype="image/jpeg")

@app.get("/export.csv")
@login_required
def export_csv():
    output=io.StringIO(); writer=csv.writer(output)
    writer.writerow(["Item","Quantity","Original Unit Price","Markup %","Markup Amount Per Item","Selling Price Per Item","Date Added"])
    for i in Item.query.order_by(Item.created_at.desc()).all():
        writer.writerow([i.name,i.quantity,f"{i.cost:.2f}",f"{i.markup:.2f}",f"{i.profit:.2f}",f"{i.selling:.2f}",i.created_at.isoformat()])
    return Response("\ufeff"+output.getvalue(),mimetype="text/csv",headers={"Content-Disposition":"attachment; filename=back-alley-items.csv"})

@app.route("/settings",methods=["GET","POST"])
@login_required
def settings():
    if request.method=="POST":
        url=request.form.get("sheets_url","").strip()
        if url and (not url.startswith("https://script.google.com/macros/s/") or not url.endswith("/exec")):
            flash("Use your deployed Google Apps Script URL ending in /exec.","error")
        else:
            session["sheets_url"]=url
            flash("Google Sheets URL saved in this browser session.","success")
    return render_template("settings.html",sheets_url=session.get("sheets_url",""))

@app.post("/api/sync")
@login_required
def sync():
    url=session.get("sheets_url","")
    if not url: return jsonify(error="Add your Google Sheets Apps Script /exec URL in Settings."),400
    rows=Item.query.order_by(Item.created_at.asc()).all()
    if not rows: return jsonify(error="There are no items to sync."),400
    payload={"action":"appendItems","items":[{"name":i.name,"cost":float(i.cost),"markup":float(i.markup),"quantity":i.quantity} for i in rows]}
    try:
        r=requests.post(url,json=payload,timeout=30); r.raise_for_status()
        result=r.json()
        if not result.get("ok"): return jsonify(error=result.get("error","Sheets returned an error.")),400
        return jsonify(ok=True,appended=result.get("appended",0))
    except Exception as e: return jsonify(error=f"Google Sheets sync failed: {e}"),502

@app.errorhandler(413)
def too_large(_): return "Upload too large. Maximum file size is 18 MB.",413

if __name__=="__main__":
    app.run(host="0.0.0.0",port=int(os.getenv("PORT","5000")),debug=os.getenv("FLASK_DEBUG")=="1")

@app.get("/health")
def health(): return {"ok": True}
