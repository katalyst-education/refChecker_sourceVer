import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => {
  const apiInstance = {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn(),
    interceptors: {
      request: { use: vi.fn() },
      response: { use: vi.fn() },
    },
  }

  return {
    apiInstance,
    logger: { debug: vi.fn(), error: vi.fn() },
    create: vi.fn(() => apiInstance),
  }
})

vi.mock('axios', () => ({
  default: {
    create: mocks.create,
  },
}))

vi.mock('./logger', () => ({ logger: mocks.logger }))

import * as api from './api'
import { useKeyStore } from '../stores/useKeyStore'

it('sends the check removal preview ETag unchanged in If-Match, not in the body', () => {
  api.removeCheckFromLibrary(17, '"fixture-plan"')
  expect(mocks.apiInstance.delete).toHaveBeenCalledWith('/check/17/library-references', {
    timeout: 120000, headers: { 'If-Match': '"fixture-plan"' },
  })
})

it('logs folder routes and status without logging private request or error payloads', async () => {
  const [request, requestError] = mocks.apiInstance.interceptors.request.use.mock.calls[0]
  const [response, responseError] = mocks.apiInstance.interceptors.response.use.mock.calls[0]
  const secret = 'fixture-private-note'
  const config = { method: 'post', url: '/folders', data: { note: secret } }
  const error = { config, response: { status: 422, data: { detail: secret } } }
  expect(request(config)).toBe(config)
  response({ status: 201, config, data: { note: secret } })
  await expect(requestError(error)).rejects.toBe(error)
  await expect(responseError(error)).rejects.toBe(error)
  expect(mocks.logger.debug).toHaveBeenCalledWith('API', 'POST /folders/*')
  expect(mocks.logger.error).toHaveBeenCalledWith('API', 'Error from /folders/*', { status: 422 })
  expect(JSON.stringify([...mocks.logger.debug.mock.calls, ...mocks.logger.error.mock.calls])).not.toContain(secret)
})

it.each(['/recheck/17', '/recheck/batch/b1', '/history/17/reextract-errors', '/check/17/chat', '/check/17/summarize'])(
  'does not log keys sent to %s', async (url) => {
    const [request, requestError] = mocks.apiInstance.interceptors.request.use.mock.calls[0]
    const [, responseError] = mocks.apiInstance.interceptors.response.use.mock.calls[0]
    const secret = 'fixture-browser-credential'
    const config = { method: 'post', url, data: { api_key: secret } }
    const error = { config, response: { status: 422, data: { detail: secret } } }
    expect(request(config)).toBe(config)
    await expect(requestError(error)).rejects.toBe(error)
    await expect(responseError(error)).rejects.toBe(error)
    expect(mocks.logger.debug).toHaveBeenCalledWith('API', 'POST ' + url)
    expect(JSON.stringify([...mocks.logger.debug.mock.calls, ...mocks.logger.error.mock.calls])).not.toContain(secret)
  },
)

describe('database availability API', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    useKeyStore.setState({ keys: {} })
  })

  it('sends browser provider credentials to the bounded health endpoint', () => {
    useKeyStore.setState({ keys: { semantic_scholar: 'ss-test', google_books: 'books-test', springer_nature: 'springer-test', paperclip: 'paperclip-test', anthropic: 'unrelated-llm-test' } })
    api.checkDatabaseHealth({ force: true })
    expect(mocks.apiInstance.post).toHaveBeenCalledWith('/databases/health', {
      force: true, semantic_scholar_api_key: 'ss-test', google_books_api_key: 'books-test', springer_nature_api_key: 'springer-test', paperclip_api_key: 'paperclip-test',
    }, { timeout: 35000 })
  })
})

describe('batch api helpers', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('posts JSON to the batch URL endpoint', () => {
    const payload = { urls: ['2401.12345'], use_llm: false }

    api.startBatchCheck(payload)

    expect(mocks.apiInstance.post).toHaveBeenCalledWith('/check/batch', payload, {
      timeout: 0,
    })
  })

  it('posts multipart form data to the batch files endpoint', () => {
    const formData = new FormData()
    formData.append('batch_label', 'Batch files')

    api.startBatchFileCheck(formData)

    expect(mocks.apiInstance.post).toHaveBeenCalledWith('/check/batch/files', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 0,
    })
  })

  it('posts to the batch cancellation endpoint', () => {
    api.cancelBatch('batch-123')

    expect(mocks.apiInstance.post).toHaveBeenCalledWith('/cancel/batch/batch-123')
  })

  it('patches the batch label endpoint', () => {
    api.updateBatchLabel('batch-123', 'Renamed batch')

    expect(mocks.apiInstance.patch).toHaveBeenCalledWith('/batch/batch-123', {
      batch_label: 'Renamed batch',
    })
  })
})

describe('reference verification api helper', () => {
  beforeEach(() => {
    mocks.apiInstance.post.mockClear()
  })

  it('disables the generic client timeout when every database is requested', () => {
    const payload = { force_all_databases: true, expected_title: 'Slow catalogue result' }

    api.verifyReferenceInCheck(17, 'index:4', payload)

    expect(mocks.apiInstance.post).toHaveBeenCalledWith(
      '/history/17/references/index%3A4/verify',
      payload,
      { timeout: 0 },
    )
  })

  it('keeps the shared client timeout for an ordinary verification', () => {
    const payload = { expected_title: 'Ordinary result' }

    api.verifyReferenceInCheck(17, 'index:4', payload)

    expect(mocks.apiInstance.post).toHaveBeenCalledWith(
      '/history/17/references/index%3A4/verify',
      payload,
      undefined,
    )
  })

  it('queues ordinary re-verification with a short request for job acceptance', () => {
    const payload = { expected_title: 'Queued result' }

    api.startReferenceVerification(17, 'index:4', payload)

    expect(mocks.apiInstance.post).toHaveBeenCalledWith(
      '/history/17/references/index%3A4/verify-async', payload,
    )
  })

  it('opens and completes a local authenticated source session', () => {
    const url = 'https://search.ebscohost.com/login.aspx?direct=true&AN=979090'

    api.beginAuthenticatedSourceSession(url)
    expect(mocks.apiInstance.post).toHaveBeenLastCalledWith(
      '/authenticated-sources/session', { url }, { timeout: 60000 },
    )

    api.completeAuthenticatedSourceSession(url)
    expect(mocks.apiInstance.post).toHaveBeenLastCalledWith(
      '/authenticated-sources/session/complete', { url }, { timeout: 60000 },
    )
  })

  it('starts a streamed all-database reference search', () => {
    const payload = { google_books_api_key: 'browser-key' }
    api.startReferenceSearch(17, 'id:ref-1', payload)
    expect(mocks.apiInstance.post).toHaveBeenCalledWith(
      '/history/17/references/id%3Aref-1/search-all', payload,
    )
  })

  it('cancels a streamed reference search', () => {
    api.cancelReferenceSearch('operation-1')
    expect(mocks.apiInstance.post).toHaveBeenCalledWith(
      '/reference-searches/operation-1/cancel',
    )
  })
})
