// Loopback-only QA transport shim for Chroma 0.5.23: its client serializes
// JSON bytes without Content-Type, which the matching local server rejects.
// Production application code and data are not changed by this helper.
import http from 'node:http'

const upstream = process.env.RA_QA_CHROMA_UPSTREAM || 'http://127.0.0.1:8003'
const port = Number(process.env.RA_QA_CHROMA_PROXY_PORT || '8004')
let failCollection = ''
let failAll = false

const server = http.createServer(async (request, response) => {
  try {
    if (request.url === '/qa/controls' && request.method === 'POST') {
      const chunks = []
      for await (const chunk of request) chunks.push(chunk)
      const body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')
      failCollection = typeof body.fail_collection === 'string' ? body.fail_collection : ''
      failAll = body.fail_all === true
      response.writeHead(200, { 'content-type': 'application/json' })
      response.end(JSON.stringify({ fail_collection: failCollection, fail_all: failAll }))
      return
    }
    if (failAll || (failCollection && request.url?.includes(failCollection))) {
      response.writeHead(503, { 'content-type': 'application/json' })
      response.end(JSON.stringify({ error: 'Forced QA retrieval outage' }))
      return
    }
    const chunks = []
    for await (const chunk of request) chunks.push(chunk)
    const body = chunks.length ? Buffer.concat(chunks) : undefined
    const headers = { ...request.headers, 'content-type': 'application/json' }
    delete headers['content-length']
    delete headers.connection
    const result = await fetch(`${upstream}${request.url}`, {
      method: request.method,
      headers,
      body,
    })
    const responseHeaders = Object.fromEntries(result.headers.entries())
    delete responseHeaders['content-encoding']
    delete responseHeaders['content-length']
    response.writeHead(result.status, responseHeaders)
    response.end(Buffer.from(await result.arrayBuffer()))
  } catch (error) {
    response.writeHead(502, { 'content-type': 'application/json' })
    response.end(JSON.stringify({ error: 'QA Chroma transport shim failed', detail: error instanceof Error ? error.message : String(error) }))
  }
})

server.listen(port, '127.0.0.1', () => {
  console.log(`QA Chroma JSON-header shim listening on 127.0.0.1:${port}`)
})
