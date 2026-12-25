// Rasmni yuklashdan oldin brauzerda kichraytirish. Telefon suratlari (5–12 MB) tez yuklanadi va server
// (nginx) hajm chegarasiga urilmaydi. Muharrir ham, oddiy fayl maydonlari ham shundan foydalanadi.
const TARGET_BYTES = 900 * 1024;

const toBlob = (canvas, type, quality) => new Promise((resolve) => canvas.toBlob(resolve, type, quality));

export async function shrinkImage(file, maxSide = 2000) {
  if (/gif|svg/.test(file.type)) return file;            // animatsiya buzilmasin
  let bitmap;
  try {
    bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  } catch (e) {
    return file;                                          // brauzer o'qiy olmasa, server tekshiradi
  }
  const webFormat = /^image\/(jpeg|png|webp)$/.test(file.type);
  let scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
  if (webFormat && scale === 1 && file.size <= TARGET_BYTES) { bitmap.close(); return file; }

  const canvas = document.createElement("canvas");
  const draw = () => {
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  };
  // PNG shaffof bo'lishi mumkin: WEBP shaffoflikni saqlaydi (Safari uni PNG qilib beradi)
  const type = file.type === "image/png" || file.type === "image/webp" ? "image/webp" : "image/jpeg";
  let blob = null;
  for (const quality of [0.88, 0.78, 0.68]) {
    draw();
    blob = await toBlob(canvas, type, quality);
    if (blob && blob.size <= TARGET_BYTES) break;
    if (quality < 0.8) scale *= 0.8;
  }
  bitmap.close();
  if (!blob || (webFormat && blob.size >= file.size)) return file;
  const ext = { "image/jpeg": ".jpg", "image/webp": ".webp", "image/png": ".png" }[blob.type] || "";
  return new File([blob], file.name.replace(/\.[^.]*$/, "") + ext, { type: blob.type });
}
