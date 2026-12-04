export const MAX_SIDE = 800;
export const ACCEPTED = ['image/jpeg', 'image/png', 'image/webp'];

export function materialPhotoUrl(code, version) {
  return code && version ? `/api/sea/catalogo/${encodeURIComponent(code)}/foto?v=${version}` : null;
}

export function fitSize(width, height, max = MAX_SIDE) {
  const scale = Math.min(1, max / Math.max(width, height));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

function readDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('arquivo ilegível'));
    reader.readAsDataURL(file);
  });
}

export async function fitJpeg(file) {
  const url = await readDataUrl(file);
  const img = await new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('imagem inválida'));
    image.src = url;
  });
  const { width, height } = fitSize(img.naturalWidth, img.naturalHeight);
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, width, height);
  ctx.drawImage(img, 0, 0, width, height);
  return canvas.toDataURL('image/jpeg', 0.85);
}
