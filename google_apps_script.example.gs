// Telegram kanal agenti -> Google Sheets
// Jadval: Kengaytmalar (Extensions) -> Apps Script -> shu kodni qo'ying -> Deploy -> New deployment -> Web app
const SECRET = 'SHU_YERGA_.env_DAGI_GOOGLE_APPS_SCRIPT_SECRET';

function doPost(e) {
  try {
    const d = JSON.parse(e.postData.contents);
    if (d.secret !== SECRET) return out({ ok: false, error: 'secret noto\'g\'ri' });
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    let sh = ss.getSheetByName(d.title) || ss.insertSheet(d.title);
    if (d.action === 'clear') {
      sh.clear();
      const n = d.header.length;
      if (sh.getMaxColumns() < n) sh.insertColumnsAfter(sh.getMaxColumns(), n - sh.getMaxColumns());
      sh.getRange(1, 1, 1, n).setValues([d.header]).setFontWeight('bold').setBackground('#d9ebff');
      sh.setFrozenRows(1);
      if (sh.getMaxRows() > 2) sh.deleteRows(3, sh.getMaxRows() - 2);
    }
    if (d.rows && d.rows.length) {
      const start = sh.getLastRow() + 1;
      const need = start + d.rows.length - 1 - sh.getMaxRows();
      if (need > 0) sh.insertRowsAfter(sh.getMaxRows(), need);
      sh.getRange(start, 1, d.rows.length, d.rows[0].length).setValues(d.rows);
    }
    return out({ ok: true });
  } catch (err) {
    return out({ ok: false, error: String(err) });
  }
}

function out(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}
