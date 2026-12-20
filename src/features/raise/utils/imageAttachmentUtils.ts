export const MAX_QUERY_IMAGES = 4;
export const CLIENT_RESIZE_THRESHOLD_BYTES = 4 * 1024 * 1024;
export const BACKEND_MAX_IMAGE_BYTES = 8 * 1024 * 1024;
export const DEFAULT_IMAGE_QUERY_PROMPT =
  'Analyze the attached image(s) against the active workspace documents.';

export const ACCEPTED_IMAGE_MIME_TYPES = new Set([
  'image/png',
  'image/jpeg',
  'image/webp',
  'image/gif',
  'image/bmp',
]);

export interface AttachedQueryImage {
  id: string;
  name: string;
  dataUri: string;
  sizeBytes: number;
}

export function estimateDataUriByteLength(dataUri: string): number {
  const commaIdx = dataUri.indexOf(',');
  if (commaIdx === -1) return dataUri.length;
  const b64 = dataUri.slice(commaIdx + 1).trim();
  if (!b64) return 0;
  let padding = 0;
  if (b64.endsWith('==')) padding = 2;
  else if (b64.endsWith('=')) padding = 1;
  return Math.max(0, Math.floor((b64.length * 3) / 4) - padding);
}

export function validateCandidateImageFiles(
  files: File[],
  existingCount: number
): { accepted: File[]; warnings: string[] } {
  const warnings: string[] = [];
  const accepted: File[] = [];
  let remaining = Math.max(0, MAX_QUERY_IMAGES - existingCount);

  for (const file of files) {
    const mime = (file.type || '').toLowerCase();
    if (!mime.startsWith('image/') || (mime && !ACCEPTED_IMAGE_MIME_TYPES.has(mime))) {
      warnings.push(`Skipped "${file.name || 'clipboard item'}": unsupported image type.`);
      continue;
    }
    if (remaining <= 0) {
      warnings.push(`Maximum ${MAX_QUERY_IMAGES} attached images per query reached.`);
      break;
    }
    accepted.push(file);
    remaining -= 1;
  }

  return { accepted, warnings };
}

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') {
        resolve(reader.result);
      } else {
        reject(new Error(`Unable to read "${file.name}".`));
      }
    };
    reader.onerror = () => reject(reader.error || new Error(`Failed reading "${file.name}".`));
    reader.readAsDataURL(file);
  });
}

async function compressDataUriForUpload(dataUri: string, mimeType: string): Promise<string> {
  if (typeof document === 'undefined' || typeof Image === 'undefined') {
    return dataUri;
  }

  const img = await new Promise<HTMLImageElement>((resolve, reject) => {
    const el = new Image();
    el.onload = () => resolve(el);
    el.onerror = () => reject(new Error('Failed to decode image for client-side resizing.'));
    el.src = dataUri;
  });

  const targetMime = mimeType === 'image/webp' ? 'image/webp' : 'image/jpeg';
  const maxDim = 2048;
  let scale = Math.min(1, maxDim / Math.max(img.width || 1, img.height || 1));

  for (const quality of [0.88, 0.76, 0.62, 0.48]) {
    const width = Math.max(1, Math.round((img.width || 1) * scale));
    const height = Math.max(1, Math.round((img.height || 1) * scale));
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) break;
    ctx.drawImage(img, 0, 0, width, height);
    const compressed = canvas.toDataURL(targetMime, quality);
    if (estimateDataUriByteLength(compressed) <= CLIENT_RESIZE_THRESHOLD_BYTES) {
      return compressed;
    }
    scale *= 0.8;
  }

  return dataUri;
}

export async function processImageFiles(
  files: File[],
  existingCount: number
): Promise<{ accepted: AttachedQueryImage[]; warnings: string[] }> {
  const { accepted: validFiles, warnings } = validateCandidateImageFiles(files, existingCount);
  const processed: AttachedQueryImage[] = [];

  for (const file of validFiles) {
    try {
      let dataUri = await readFileAsDataUrl(file);
      let sizeBytes = Math.max(file.size || 0, estimateDataUriByteLength(dataUri));

      if (sizeBytes > CLIENT_RESIZE_THRESHOLD_BYTES) {
        dataUri = await compressDataUriForUpload(dataUri, file.type);
        sizeBytes = estimateDataUriByteLength(dataUri);
      }

      if (sizeBytes > BACKEND_MAX_IMAGE_BYTES) {
        warnings.push(
          `Skipped "${file.name || 'image'}": exceeds 8 MB upload limit even after compression.`
        );
        continue;
      }

      processed.push({
        id: `img-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        name: file.name || `pasted-image-${processed.length + 1}.png`,
        dataUri,
        sizeBytes,
      });
    } catch (err) {
      warnings.push(err instanceof Error ? err.message : `Failed to process "${file.name}".`);
    }
  }

  return { accepted: processed, warnings };
}
