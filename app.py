import os, io, csv, json, base64, secrets
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from datetime import datetime, timezone
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify, Response
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text
from PIL import Image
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
    return {"business_name": "Black Label", "currency": os.getenv("CURRENCY_SYMBOL", "$"),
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
    return render_template("snipper.html", gemini_ready=bool(os.getenv("GEMINI_API_KEY")))

@app.route("/api/scan", methods=["POST"])
@login_required
def scan():
    if not os.getenv("GEMINI_API_KEY"):
        return jsonify(error="Add GEMINI_API_KEY to your Render environment variables first."), 400
    f = request.files.get("image")
    if not f:
        return jsonify(error="Choose a catalogue image first."), 400
    try:
        image = Image.open(f.stream).convert("RGB")
        original_w, original_h = image.size
        preview = image.copy()
        preview.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
        buf=io.BytesIO(); preview.save(buf, format="JPEG", quality=88)
        prompt = """Perform OCR and item detection on this shop catalogue screenshot. It may contain a dense grid of bordered item cards. Scan every row from top to bottom and every card in each row from left to right, returning each visible card exactly once.

For each card, visually identify the pictured item and read the price printed on that same card (usually below the picture). The printed price is the only source of the price: do not infer or look up a price from a logo, brand, item identity, market value, or a neighboring card. Ignore decorative currency symbols that are not part of the price label. Keep the printed amount exact, including all digits; return it as a number without a currency sign or thousands separators. If the item's logo or label is readable, include it in the short item description, but never use it to guess the price. Use consistent short names for visually identical items across cards and photos, favoring readable brand or model text. Skip a card only when its price cannot be read; never guess.

Return ONLY JSON in this shape: {"items":[{"name":"short visual description","price":8000,"box":[ymin,xmin,ymax,xmax],"confidence":0.95}]}. The box must enclose that individual card, including its item and printed price label. Coordinates are normalized 0-1000 relative to the supplied image. Confidence is 0-1 and reflects how clearly the printed price can be read. Include all readable cards, including cards in the last or partially visible row."""
        body={"contents":[{"parts":[{"text":prompt},{"inline_data":{"mime_type":"image/jpeg","data":base64.b64encode(buf.getvalue()).decode()}}]}],
              "generationConfig":{"temperature":0.1,"responseMimeType":"application/json"}}
        r=requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
                        params={"key":os.environ["GEMINI_API_KEY"]},json=body,timeout=180)
        r.raise_for_status()
        raw=r.json()["candidates"][0]["content"]["parts"][0]["text"]
        found=json.loads(raw).get("items",[])
        results={}
        for it in found:
            try:
                name=str(it.get("name","Unidentified item")).strip()[:200] or "Unidentified item"
                cost=Decimal(str(it["price"]))
                box=[max(0,min(1000,float(x))) for x in it["box"]]
                if cost <= 0 or cost > Decimal("999999999") or len(box)!=4: continue
                ymin,xmin,ymax,xmax=box
                x1,y1=int(xmin/1000*original_w),int(ymin/1000*original_h)
                x2,y2=int(xmax/1000*original_w),int(ymax/1000*original_h)
                if x2-x1<8 or y2-y1<8: continue
                crop=image.crop((x1,y1,x2,y2-max(1,int((y2-y1)*.22))))
                out=io.BytesIO(); crop.save(out,format="JPEG",quality=88)
                key=(" ".join(name.casefold().split()),cost)
                if key in results:
                    results[key]["quantity"] += 1
                else:
                    results[key]={"name":name,"cost":str(cost),"markup":"25","quantity":1,
                                  "confidence":float(it.get("confidence",.5)),
                                  "image":base64.b64encode(out.getvalue()).decode()}
            except (ValueError,TypeError,KeyError,InvalidOperation): continue
        return jsonify(items=list(results.values()))
    except requests.RequestException as e:
        return jsonify(error=f"Gemini request failed: {e}"), 502
    except Exception as e:
        return jsonify(error=f"Could not scan that image: {e}"), 400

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
    return render_template("settings.html",sheets_url=session.get("sheets_url",""),gemini_ready=bool(os.getenv("GEMINI_API_KEY")))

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
