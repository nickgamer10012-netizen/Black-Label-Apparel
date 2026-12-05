/**
 * Item Snipper → Google Sheets bridge
 *
 * Setup:
 * 1. Open your Google Sheet.
 * 2. Extensions → Apps Script.
 * 3. Replace the editor contents with this file.
 * 4. Save, then Deploy → New deployment → Web app.
 * 5. Execute as: Me. Who has access: Anyone (or your organisation, if supported).
 * 6. Deploy, authorize, and copy the Web app URL ending in /exec.
 * 7. Paste that URL into the desktop app's Google Sheets URL field.
 *
 * Security note: Anyone who has the deployed URL may be able to append rows.
 * Keep the URL private. For stronger access control, add a shared secret and
 * require it in both this script and the desktop app.
 */
function doPost(e) {
  try {
    const payload = JSON.parse((e && e.postData && e.postData.contents) || "{}");
    if (payload.action !== "appendItems" || !Array.isArray(payload.items)) {
      return json_({ ok: false, error: "Expected action=appendItems and an items array." });
    }

    const ss = SpreadsheetApp.getActiveSpreadsheet();
    let sheet = ss.getSheetByName("Items");
    if (!sheet) sheet = ss.insertSheet("Items");

    const headers = ["Item", "Quantity", "Original Unit Price", "Markup %", "Markup Amount Per Item", "Selling Price Per Item", "Date Added"];
    if (sheet.getLastRow() === 0) {
      sheet.appendRow(headers);
    } else {
      const currentHeaders = sheet.getRange(1, 1, 1, sheet.getLastColumn()).getValues()[0];
      if (currentHeaders[0] === "Item" && currentHeaders[1] === "Original Price") {
        sheet.insertColumnAfter(1);
        sheet.getRange(1, 2).setValue("Quantity");
        if (sheet.getLastRow() > 1) {
          sheet.getRange(2, 2, sheet.getLastRow() - 1, 1).setValue(1);
        }
      }
    }

    const now = new Date();
    const rows = payload.items.map(item => {
      const name = String(item.name || "Item").slice(0, 200);
      const quantity = Number(item.quantity === undefined ? 1 : item.quantity);
      const cost = Number(item.cost);
      const markup = Number(item.markup);
      if (!Number.isInteger(quantity) || quantity < 1 || !Number.isFinite(cost) ||
          !Number.isFinite(markup) || cost < 0 || markup < 0) {
        throw new Error("Invalid quantity, price, or markup for " + name);
      }
      const markupAmount = Math.round(cost * markup) / 100;
      const selling = Math.round((cost + markupAmount) * 100) / 100;
      return [name, quantity, cost, markup, markupAmount, selling, now];
    });

    if (rows.length) {
      sheet.getRange(sheet.getLastRow() + 1, 1, rows.length, 7).setValues(rows);
      const start = sheet.getLastRow() - rows.length + 1;
      sheet.getRange(start, 3, rows.length, 1).setNumberFormat('$#,##0.00');
      sheet.getRange(start, 4, rows.length, 1).setNumberFormat('0.0"%"');
      sheet.getRange(start, 5, rows.length, 2).setNumberFormat('$#,##0.00');
      sheet.getRange(start, 7, rows.length, 1).setNumberFormat('yyyy-mm-dd hh:mm');
    }
    return json_({ ok: true, appended: rows.length });
  } catch (err) {
    return json_({ ok: false, error: String(err) });
  }
}

function doGet() {
  return json_({ ok: true, message: "Item Snipper Google Sheets bridge is ready." });
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
