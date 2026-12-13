import assert from 'node:assert/strict'

import { test } from 'vitest'

import { parseDataUrl } from './data-url'

test('parseDataUrl accepts a charset parameter before the payload', () => {
  const svg = '<svg><text>one</text></svg>'
  const result = parseDataUrl(`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`)

  assert.equal(result.mimeType, 'image/svg+xml')
  assert.equal(result.buffer.toString('utf8'), svg)
})

test('parseDataUrl accepts base64 combined with other parameters', () => {
  const result = parseDataUrl('data:text/plain;charset=utf-8;base64,SGVsbG8=')

  assert.equal(result.mimeType, 'text/plain')
  assert.equal(result.buffer.toString('utf8'), 'Hello')
})

test('parseDataUrl still parses a plain base64 data URL', () => {
  const result = parseDataUrl('data:image/png;base64,iVBORw0KGgo=')

  assert.equal(result.mimeType, 'image/png')
  assert.deepEqual([...result.buffer.subarray(0, 4)], [0x89, 0x50, 0x4e, 0x47])
})

test('parseDataUrl defaults the media type when none is given', () => {
  const result = parseDataUrl('data:;base64,SGVsbG8=')

  assert.equal(result.mimeType, 'application/octet-stream')
  assert.equal(result.buffer.toString('utf8'), 'Hello')
})

test('parseDataUrl rejects a data URL with no payload separator', () => {
  assert.throws(() => parseDataUrl('data:image/svg+xml;charset=utf-8'), /Invalid data URL/)
})
