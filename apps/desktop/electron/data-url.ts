// Parse a data URL into its media type and decoded bytes.
//
// The header may carry parameters before the comma — Mermaid diagrams are
// `data:image/svg+xml;charset=utf-8,<svg>`, and `;base64` can appear with
// other parameters (`;charset=utf-8;base64`). Only the media type is kept;
// parameters other than the base64 marker do not affect decoding.
function parseDataUrl(rawUrl) {
  const match = String(rawUrl || '').match(/^data:([^;,]+)?((?:;[^,]*)*),(.*)$/s)

  if (!match) {
    throw new Error('Invalid data URL')
  }

  const mimeType = match[1] || 'application/octet-stream'
  const parameters = (match[2] || '').split(';').map(parameter => parameter.trim().toLowerCase())
  const encoded = match[3] || ''
  const buffer = parameters.includes('base64')
    ? Buffer.from(encoded, 'base64')
    : Buffer.from(decodeURIComponent(encoded), 'utf8')

  return { buffer, mimeType }
}

export { parseDataUrl }
