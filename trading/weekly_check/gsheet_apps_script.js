/**
 * Google Apps Script for the "Daily PnL" sheet (paste into the sheet: Extensions -> Apps Script).
 * Deploy -> New deployment -> Web app, Execute as: Me, Who has access: Anyone. After editing the code:
 * Deploy -> Manage deployments -> Edit -> Version: New version (Save alone does not update the live link).
 * Project Settings -> Script Properties: TOKEN = a random password (openssl rand -hex 24), same as GSHEET_TOKEN in trading/.env.
 * One row per day: Date (dd/mm/yyyy) | Total | one column per strategy; green = profit, red = loss, blank = no trade,
 * bold centred header, borders, frozen header + date column. The same date sent again overwrites that row.
 * Touches no other tab.
 */
const SHEET_NAME = 'Daily PnL';
const GREEN = '#b7e1cd', RED = '#f4c7c3', HEAD = '#f1f3f4';

function doPost(e) {
  let body;
  try { body = JSON.parse(e.postData.contents); } catch (err) { return reply_({ ok: false, error: 'bad json' }); }
  const secret = PropertiesService.getScriptProperties().getProperty('TOKEN');
  if (!secret || body.token !== secret) return reply_({ ok: false, error: 'bad token' });
  if (!/^\d{4}-\d{2}-\d{2}$/.test(body.date || '')) return reply_({ ok: false, error: 'bad date' });
  const shown = body.date.slice(8, 10) + '/' + body.date.slice(5, 7) + '/' + body.date.slice(0, 4);   // dd/mm/yyyy

  const lock = LockService.getScriptLock();
  lock.waitLock(20000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    let sh = ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME);
    if (sh.getLastRow() === 0) sh.getRange(1, 1, 1, 2).setValues([['Date', 'Total']]);

    const header = sh.getRange(1, 1, 1, sh.getLastColumn()).getValues()[0].map(String);
    const values = body.values || {};
    Object.keys(values).forEach(function (k) {
      if (header.indexOf(k) < 0) { header.push(k); sh.getRange(1, header.length).setValue(k); }
    });

    const row = header.map(function (h) {
      if (h === 'Date') return shown;
      if (h === 'Total') return Number(body.total) || 0;
      const v = Number(values[h]);
      return (h in values && v !== 0) ? v : '';          // blank = no trade that day
    });

    const last = sh.getLastRow();
    let at = -1;
    if (last > 1) {
      const dates = sh.getRange(2, 1, last - 1, 1).getDisplayValues().map(function (r) { return r[0]; });
      at = dates.indexOf(shown);
      if (at < 0) at = dates.indexOf(body.date);       // rows written by the first version (yyyy-mm-dd)
    }
    const target = at >= 0 ? at + 2 : last + 1;
    sh.getRange(target, 1).setNumberFormat('@');
    sh.getRange(target, 1, 1, row.length).setValues([row]);
    format_(sh, header.length);
    return reply_({ ok: true, row: target, updated: at >= 0 });
  } finally {
    lock.releaseLock();
  }
}

function format_(sh, cols) {
  const rows = Math.max(sh.getLastRow(), 2);
  sh.getRange(1, 1, 1, cols).setFontWeight('bold').setHorizontalAlignment('center').setBackground(HEAD).setWrap(false);
  sh.getRange(2, 1, rows - 1, cols).setHorizontalAlignment('center');
  sh.getRange(2, 2, rows - 1, cols - 1).setNumberFormat('#,##0;-#,##0');
  sh.getRange(1, 2, rows, 1).setFontWeight('bold');                       // Total column bold
  sh.getRange(1, 1, rows, cols).setBorder(true, true, true, true, true, true, '#cccccc', SpreadsheetApp.BorderStyle.SOLID);
  sh.setFrozenRows(1);
  sh.setFrozenColumns(1);
  const rng = sh.getRange(2, 2, sh.getMaxRows() - 1, Math.max(cols - 1, 1));
  const keep = sh.getConditionalFormatRules().filter(function (r) {
    return r.getRanges().every(function (x) { return x.getSheet().getName() !== SHEET_NAME; });
  });
  keep.push(SpreadsheetApp.newConditionalFormatRule().whenNumberGreaterThan(0).setBackground(GREEN).setRanges([rng]).build());
  keep.push(SpreadsheetApp.newConditionalFormatRule().whenNumberLessThan(0).setBackground(RED).setRanges([rng]).build());
  sh.setConditionalFormatRules(keep);
  sh.autoResizeColumns(1, cols);
}

function doGet() { return reply_({ ok: true, info: 'Daily PnL receiver is running' }); }

function reply_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}
