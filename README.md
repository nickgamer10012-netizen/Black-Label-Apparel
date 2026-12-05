# Black Label Apparel — Web Edition

A browser-based rebuild of the supplied Windows Item Snipper application.

## Included features
- Dark responsive business dashboard with catalogue totals and potential profit.
- Upload several catalogue screenshots, select a local image folder, or load the committed Pawn Shop Items photos for OCR; manually drag to crop an item.
- Local Tesseract OCR scans the printed prices and readable item text on catalogue cards without sending images to an external AI service.
- Duplicate item names with the same unit price and markup are combined into one catalogue row with a quantity.
- Review/edit OCR-detected names and prices before saving.
- Item catalogue with search, edit, delete and image thumbnails.
- 25% default markup and live selling-price calculations.
- CSV export.
- Google Sheets sync using the supplied `Code.gs` Apps Script bridge.
- Optional password-protected admin login.
- SQLite locally; PostgreSQL when `DATABASE_URL` is configured.

## Run locally
1. Install Python 3.11+ and Tesseract OCR. On Windows, install Tesseract and add `tesseract.exe` to your `PATH`.
2. In this folder run `python -m venv .venv`.
3. Activate it, then run `pip install -r requirements.txt`.
4. Copy `.env.example` to `.env` and set values.
5. Run `python app.py` and visit http://localhost:5000.

## Deploy to Render
1. Push this folder to GitHub.
2. In Render choose **New + → Blueprint** and connect that repository, or create a Python Web Service.
3. Use build command `pip install -r requirements.txt` and start command `gunicorn app:app`.
4. Add environment variables:
   - `SECRET_KEY`: a long random secret.
   - `ADMIN_PASSWORD`: a strong admin password.
   - `DATABASE_URL`: PostgreSQL connection string (recommended for durable data).
5. Deploy and open the Render URL.

### Important storage note
The default SQLite database is suitable for local testing. Render's normal web-service filesystem is ephemeral. For durable catalogue data and images, configure a managed PostgreSQL database with `DATABASE_URL`. This app stores item images as database blobs. Render installs the Tesseract OCR engine from `apt.txt`.

### Google Sheets
Deploy the supplied `Code.gs` in the target Google Sheet as a Web App. Paste its `/exec` URL into Settings & Sync. The sync appends rows, so repeated syncs append duplicates; use it as a manual export/snapshot unless you extend the Apps Script with de-duplication.

### Security
Set `ADMIN_PASSWORD` before sharing the site. If unset, login is disabled. Keep secrets in Render environment variables, never in GitHub. Use a unique `SECRET_KEY`. Do not commit `.env`.
