import { describe, expect, it } from 'vitest'

import { deliveryTargetFromCommand, dispatchedTo, replyTextFromResult } from './agent-delivery'

// Sender-side inter-agent deliveries render as "Messaged X" / "Message from
// X" notices instead of terminal transcript rows. This pins the detection
// (the canonical Bot Mode command shape) and the reply extraction.
describe('delivery command detection', () => {
  it('matches the canonical delivery command', () => {
    const cmd = 'hermes -p turqoise chat --in ~ -c "Bot Chat" -Q -q "Message from 🤖 Hermes (@hermes): hi there"'

    expect(deliveryTargetFromCommand(cmd)).toBe('turqoise')
  })

  it('matches with a cd prefix and timeout wrapper', () => {
    const cmd = 'cd ~ && timeout 240 hermes -p mr-tester chat --in "~" -Q -q "Message from 🤖 Hermes: hello"'

    expect(deliveryTargetFromCommand(cmd)).toBe('mr-tester')
  })

  it('ignores ordinary terminal commands', () => {
    expect(deliveryTargetFromCommand('ls -la')).toBeNull()
    expect(deliveryTargetFromCommand('hermes -p turqoise chat -q "plain question"')).toBeNull()
    expect(deliveryTargetFromCommand('hermes sessions list')).toBeNull()
  })
})

describe('reply extraction', () => {
  it('strips session_id bookkeeping and keeps the reply', () => {
    const output = 'session_id: 20260813_220347_f69ac6\nHi Hermes! Good to hear from you.'

    expect(replyTextFromResult({ output })).toBe('Hi Hermes! Good to hear from you.')
  })

  it('unwraps JSON-shaped terminal results', () => {
    const result = JSON.stringify({ exit_code: 0, output: 'session_id: abc\nack' })

    expect(replyTextFromResult(result)).toBe('ack')
  })

  it('returns empty for empty results', () => {
    expect(replyTextFromResult(undefined)).toBe('')
    expect(replyTextFromResult({ output: '' })).toBe('')
  })
})

describe('dispatchedTo result handling', () => {
  const earlier = (result?: unknown) => [
    {
      role: 'assistant',
      content: [{ type: 'tool-call', toolName: 'message_agent', args: { target: 'bot_a' }, result }]
    }
  ]

  it('does not exempt after a rejected dispatch with a bare error result', () => {
    expect(dispatchedTo(earlier({ error: '@bot_a messaged you this turn', reason: 'unknown' }), ['bot_a'])).toBe(false)
  })

  it('does not exempt after an explicit failure status', () => {
    expect(dispatchedTo(earlier({ status: 'refused', error: 'nope' }), ['bot_a'])).toBe(false)
  })

  it('still exempts after a queued dispatch', () => {
    expect(dispatchedTo(earlier({ status: 'queued', delivery_id: 'd1' }), ['bot_a'])).toBe(true)
  })

  it('still exempts after an ambiguous dispatch', () => {
    expect(dispatchedTo(earlier({ status: 'ambiguous', delivery_id: 'd1', error: 'unknown outcome' }), ['bot_a'])).toBe(
      true
    )
  })

  it('still exempts when the result is missing', () => {
    expect(dispatchedTo(earlier(undefined), ['bot_a'])).toBe(true)
  })
})
