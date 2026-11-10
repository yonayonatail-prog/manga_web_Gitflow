export function isReferenceURL(value) {
  if (typeof value !== 'string' || value.length > 2048 || !/^https?:\/\//.test(value)) return false;
  try {
    const url = new URL(value);
    return Boolean(url.hostname && !url.username && !url.password);
  } catch {
    return false;
  }
}
