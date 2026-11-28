/**
 * Google Apps Script Web App for saving Telegram payment screenshots into
 * a separate Google Drive folder owned by your Google account.
 *
 * Setup (one-time, inside your "Bot Database" Google Sheet):
 *   1. Open Extensions -> Apps Script
 *   2. Paste this entire file and save
 *   3. Click Deploy -> New deployment -> Type: Web app
 *      - Execute as: Me
 *      - Who has access: Anyone
 *   4. Authorize Drive access and copy the Web App URL
 *   5. Put the URL in Bot Database -> system_config tab:
 *        key = drive_webapp_url | value = <your Web App URL>
 *      (Optional) Set SECRET below and add key = drive_webapp_secret in system_config
 */

var DEFAULT_FOLDER_NAME = "Khant Bot Payment Screenshots";
var SHARED_SECRET = ""; // Optional: set matching secret in system_config["drive_webapp_secret"]

function doPost(e) {
  try {
    var data = JSON.parse(e.postData.contents || "{}");

    if (SHARED_SECRET && data.secret !== SHARED_SECRET) {
      return _json({ status: "error", message: "Unauthorized" });
    }

    var folderId = (data.folderId || "").trim();
    var folderName = (data.folderName || DEFAULT_FOLDER_NAME).trim();
    var folder = _getOrCreateFolder(folderId, folderName);

    var filename = data.filename || ("payment_" + new Date().getTime() + ".jpg");
    var mimetype = data.mimetype || "image/jpeg";
    var bytes = Utilities.base64Decode(data.file || "");
    var blob = Utilities.newBlob(bytes, mimetype, filename);

    var file = folder.createFile(blob);

    return _json({
      status: "success",
      fileId: file.getId(),
      fileUrl: "https://drive.google.com/file/d/" + file.getId() + "/view",
      folderId: folder.getId(),
      folderUrl: folder.getUrl()
    });
  } catch (err) {
    return _json({ status: "error", message: err.toString() });
  }
}

function _getOrCreateFolder(folderId, folderName) {
  if (folderId) {
    return DriveApp.getFolderById(folderId);
  }
  var iter = DriveApp.getFoldersByName(folderName);
  if (iter.hasNext()) {
    return iter.next();
  }
  return DriveApp.createFolder(folderName);
}

function _json(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
