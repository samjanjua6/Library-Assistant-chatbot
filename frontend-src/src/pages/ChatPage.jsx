import { History, Paperclip, Plus, Trash2, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { useSearchParams } from 'react-router-dom'
import ChatInput from '../components/ChatInput'
import ConfirmModal from '../components/ConfirmModal'
import MessageList from '../components/MessageList'
import { Button, Notice, Pager } from '../components/ui'
import { day, getJson, request, sendJson } from '../lib/api'
import { said, t } from '../lib/language'
import { usePages } from '../lib/pages'
import { useSession } from '../lib/session'

const DONE_SENTINEL = '[DONE]'
const SUGGESTIONS = [
  'Which books do you have by Allama Iqbal?',
  'When are my books due?',
  'How many books can I borrow?',
  'What happens if I return a book late?',
]

function useWebSocket(token, sessionId, onChunk, onStatusChange, skipReconnectRef) {
  const wsRef = useRef(null)
  const reconnectTimer = useRef(null)
  // The chat may have got its id after the connection was opened, so reconnect to the current one
  const connectRef = useRef(null)

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      if (skipReconnectRef?.current) {
        skipReconnectRef.current = false
        return
      }
      wsRef.current.close(1000)
    }
    
    if (!token) return

    onStatusChange('connecting')

    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:'
    let url = `${proto}//${location.host}/ws/chat?token=${encodeURIComponent(token)}`
    if (sessionId) {
      url += `&session_id=${sessionId}`
    }
    
    const ws = new WebSocket(url)
    wsRef.current = ws

    ws.onopen    = () => { if (wsRef.current === ws) onStatusChange('online') }
    ws.onmessage = (e) => { if (wsRef.current === ws) onChunk(e.data) }
    ws.onclose   = (e) => {
      if (wsRef.current !== ws) return
      onStatusChange('offline')
      if (e.code === 1008) {
        onStatusChange('expired')
      } else if (e.code !== 1000) {
        reconnectTimer.current = setTimeout(() => connectRef.current(), 3000)
      }
    }
    ws.onerror = () => { if (wsRef.current === ws) onStatusChange('error') }
  }, [token, sessionId, onChunk, onStatusChange, skipReconnectRef])

  useEffect(() => {
    connectRef.current = connect
    connect()
    return () => {
      clearTimeout(reconnectTimer.current)
      if (skipReconnectRef?.current) {
        return
      }
      wsRef.current?.close(1000)
    }
  }, [connect, skipReconnectRef])

  const send = useCallback((text) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(text)
    }
  }, [])

  return { send }
}

export default function ChatPage() {
  const [params, setParams] = useSearchParams()
  const { token, user, site, signOut } = useSession()

  const [messages, setMessages]     = useState([])
  const [draft, setDraft]           = useState('')
  const [isOnline, setIsOnline]     = useState(false)
  const [isLost, setIsLost]         = useState(false) // stays on while reconnecting
  const [isStreaming, setIsStreaming] = useState(false)
  const [toolStatus, setToolStatus] = useState('')
  const [sessions, setSessions] = useState([])
  const { shown: shownSessions, pager: sessionPager } = usePages(sessions, 20)
  const [showHistory, setShowHistory] = useState(false)
  const [chatToDelete, setChatToDelete] = useState(null)
  // Coming back from another page continues the same chat
  const [activeSessionId, setActiveSessionId] = useState(() => Number(sessionStorage.getItem('zylo_chat')) || null)
  const skipWsReconnectRef = useRef(false)
  // The chat that is already on screen. Loading it again would overwrite the reply being written.
  const shownSessionRef = useRef(null)

  useEffect(() => { document.title = `${t('Assistant')} · ${site.library}` }, [site.library])
  useEffect(() => {
    if (activeSessionId) sessionStorage.setItem('zylo_chat', activeSessionId)
    else sessionStorage.removeItem('zylo_chat')
  }, [activeSessionId])

  // Another page can bring a question along: /chat?ask=...
  useEffect(() => {
    if (!params.get('ask')) return
    setDraft(params.get('ask'))
    setParams({}, { replace: true })
  }, [params, setParams])

  // ── Session document state ──────────────────────────────────────────────────
  const [activeDocumentName, setActiveDocumentName] = useState('')
  const [uploadStatus, setUploadStatus] = useState(null) // null | 'uploading' | 'processing' | 'ready' | 'failed'
  const [uploadError, setUploadError] = useState('')
  const docPollRef = useRef(null)

  const fetchSessions = useCallback(() => getJson('/api/chat/sessions').then(setSessions).catch(() => {}), [])
  useEffect(() => { fetchSessions() }, [fetchSessions])

  // Fetch messages when active session changes
  useEffect(() => {
    if (!activeSessionId) {
      shownSessionRef.current = null
      setMessages([])
      return
    }
    if (shownSessionRef.current === activeSessionId) return
    shownSessionRef.current = activeSessionId

    getJson(`/api/chat/sessions/${activeSessionId}/messages`).then((data) => {
      // Another chat may have been opened while this one was loading
      if (shownSessionRef.current !== activeSessionId) return
      setMessages(data.map((m) => ({ id: m.id, text: m.content, type: m.role === 'model' ? 'bot' : 'user', streaming: false })))
    }).catch(() => {
      if (shownSessionRef.current === activeSessionId) setActiveSessionId(null) // deleted in the meantime
    })
  }, [activeSessionId])

  const openChat = (id) => {
    skipWsReconnectRef.current = false
    setActiveSessionId(id)
    setMessages((old) => (id === activeSessionId ? old : []))
    setShowHistory(false)
  }

  // Append a brand-new message bubble
  const addMessage = useCallback((text, type) => {
    setMessages(prev => [...prev, { id: Date.now() + Math.random(), text, type, streaming: false }])
  }, [])

  // Start a streaming bot bubble (empty, will be filled token-by-token)
  const startBotStream = useCallback(() => {
    const id = Date.now() + Math.random()
    setMessages(prev => [...prev, { id, text: '', type: 'bot', streaming: true }])
    setIsStreaming(true)
    return id
  }, [])

  // Append a token chunk to the last streaming bubble
  const appendToLastBot = useCallback((chunk) => {
    setMessages(prev => {
      const copy = [...prev]
      const last = copy[copy.length - 1]
      if (last?.streaming) {
        copy[copy.length - 1] = { ...last, text: last.text + chunk }
      }
      return copy
    })
  }, [])

  // Mark the last streaming bubble as complete
  const finishBotStream = useCallback(() => {
    setMessages(prev => {
      const copy = [...prev]
      const last = copy[copy.length - 1]
      if (last?.streaming) {
        copy[copy.length - 1] = { ...last, streaming: false }
      }
      return copy
    })
    setIsStreaming(false)
  }, [])

  // Track whether we have an active streaming bubble
  const streamingRef = useRef(false)

  const handleChunk = useCallback((data) => {
    if (data.startsWith('[SESSION_ID:')) {
      const newId = parseInt(data.replace('[SESSION_ID:', '').replace(']', ''))
      if (shownSessionRef.current !== newId) {
        shownSessionRef.current = newId
        skipWsReconnectRef.current = true
        setActiveSessionId(newId)
      }
      fetchSessions() // to refresh sidebar
      return
    }
    if (data.startsWith('[METRICS:')) {
      const metricsJson = data.replace('[METRICS:', '').replace(/\]$/, '')
      try {
        const metrics = JSON.parse(metricsJson)
        setMessages(prev => {
          const copy = [...prev]
          for (let i = copy.length - 1; i >= 0; i--) {
            if (copy[i].type === 'bot') {
              copy[i] = { ...copy[i], metrics }
              break
            }
          }
          return copy
        })
      } catch (e) {
        console.error("Failed to parse metrics:", e)
      }
      return
    }
    if (data.startsWith('[CHUNKS:')) {
      const chunksJson = data.replace('[CHUNKS:', '').replace(/\]$/, '')
      try {
        const chunks = JSON.parse(chunksJson)
        setMessages(prev => {
          const copy = [...prev]
          for (let i = copy.length - 1; i >= 0; i--) {
            if (copy[i].type === 'bot') {
              copy[i] = { ...copy[i], chunks }
              break
            }
          }
          return copy
        })
      } catch (e) {
        console.error("Failed to parse chunks:", e)
      }
      return
    }
    if (data.startsWith('[DOC_READY:')) {
      try {
        const json = data.replace('[DOC_READY:', '').replace(/\]$/, '')
        const info = JSON.parse(json)
        setActiveDocumentName(info.filename)
        setUploadStatus('ready')
      } catch (e) { /* ignore */ }
      return
    }
    if (data.startsWith('[DOC_STATUS:')) {
      try {
        const json = data.replace('[DOC_STATUS:', '').replace(/\]$/, '')
        const info = JSON.parse(json)
        if (info.status === 'ready') {
          setActiveDocumentName(info.filename)
          setUploadStatus('ready')
          if (docPollRef.current) clearInterval(docPollRef.current)
        } else if (info.status === 'failed') {
          setUploadStatus('failed')
          setUploadError(said(info.error_message || 'The file could not be read.'))
          if (docPollRef.current) clearInterval(docPollRef.current)
        } else {
          // 'pending' and 'processing' both show the spinner — 'pending' means
          // the ARQ job hasn't been picked up yet, which is visually the same
          setUploadStatus('processing')
        }
      } catch (e) { /* ignore */ }
      return
    }
    if (data.startsWith('[STATUS:')) {
      const statusMsg = data.replace('[STATUS:', '').replace(/\]$/, '')
      setToolStatus(said(statusMsg))
      return
    }
    // First non-DONE message after quiet period → start a new bubble
    if (data === DONE_SENTINEL) {
      finishBotStream()
      streamingRef.current = false
      setToolStatus('')
      return
    }
    if (!streamingRef.current) {
      startBotStream()
      streamingRef.current = true
      setToolStatus('')
    }
    appendToLastBot(data)
  }, [startBotStream, appendToLastBot, finishBotStream, fetchSessions])

  const handleStatus = useCallback((status) => {
    setIsOnline(status === 'online')
    if (status === 'online') setIsLost(false)
    else {
      // The rest of a reply that was being written will not come any more
      finishBotStream()
      streamingRef.current = false
      setToolStatus('')
      if (status !== 'connecting') setIsLost(true)
    }
    if (status === 'expired') signOut('/login?expired=1')
  }, [finishBotStream, signOut])

  const { send } = useWebSocket(token, activeSessionId, handleChunk, handleStatus, skipWsReconnectRef)

  // The file shown above the input belongs to one chat, so forget it when another one is opened
  useEffect(() => () => {
    clearInterval(docPollRef.current)
    setUploadStatus(null)
    setActiveDocumentName('')
  }, [activeSessionId])

  // ── File upload handler ─────────────────────────────────────────────────────
  /** A file belongs to a chat, so start one when there is none yet. */
  const chatForFile = async () => {
    if (activeSessionId) return activeSessionId
    const { id } = await sendJson('/api/chat/sessions')
    shownSessionRef.current = id
    skipWsReconnectRef.current = false
    // Opening a chat clears the file above the box, so that has to happen before the new file is shown
    flushSync(() => setActiveSessionId(id))
    fetchSessions()
    return id
  }

  const handleFileUpload = async (file) => {
    const isPicture = /\.(jpe?g|png|webp)$/i.test(file.name)
    clearInterval(docPollRef.current)
    try {
      const id = await chatForFile()
      setUploadError('')
      setActiveDocumentName(file.name)
      setUploadStatus('uploading')
      const body = new FormData()
      body.append('file', file)
      const path = `/api/chat/sessions/${id}/${isPicture ? 'upload-image' : 'upload'}`
      const answer = await (await request(path, { method: 'POST', body })).json()
      if (isPicture) {
        // The text in the picture goes into the box, where it can be corrected before sending
        setDraft((old) => (old ? `${old}\n\n${answer.text}` : answer.text))
        setUploadStatus(null)
      } else {
        // The server reads the file after answering, so ask every 2 seconds if it is ready
        setUploadStatus('processing')
        docPollRef.current = setInterval(() => send(`[CHECK_DOC:${answer.document_id}]`), 2000)
      }
    } catch (e) {
      setUploadStatus('failed')
      setUploadError(e.message)
    }
  }

  const handleSend = (text) => {
    if (!isOnline || isStreaming || toolStatus) return
    streamingRef.current = false
    addMessage(text, 'user')
    send(text)
    setDraft('')
    setToolStatus(t('Thinking…'))
  }

  const deleteChat = async (id) => {
    try {
      await request(`/api/chat/sessions/${id}`, { method: 'DELETE' })
      setSessions((prev) => prev.filter((s) => s.id !== id))
      if (activeSessionId === id) openChat(null)
    } catch (e) {
      setUploadStatus('failed')
      setUploadError(e.message)
    }
  }

  // The page greets people itself, so what the assistant said before the first question is left out
  const firstQuestion = messages.findIndex((m) => m.type === 'user')
  const conversation = firstQuestion < 0 ? [] : messages.slice(firstQuestion)

  return (
    <div className="h-full flex flex-col">
      <ConfirmModal
        isOpen={Boolean(chatToDelete)}
        onClose={() => setChatToDelete(null)}
        onConfirm={() => deleteChat(chatToDelete.id)}
        title={t('Delete this chat?')}
        message={t('"{name}" and its files will be deleted. This cannot be undone.', { name: chatToDelete?.title || t('New chat') })}
        confirmText={t('Delete')}
      />
      <div className="border-b border-line bg-card lg:bg-transparent">
        <div className="max-w-3xl mx-auto px-4 py-3 flex items-center justify-between gap-2">
          <h1 className="text-lg font-bold">{t('Assistant')}</h1>
          <div className="flex gap-2">
            {sessions.length > 0 && (
              <Button small aria-expanded={showHistory} onClick={() => { setShowHistory(!showHistory); fetchSessions() }}>
                <History size={14} aria-hidden /> {t('Past chats')}
              </Button>
            )}
            {conversation.length > 0 && <Button small onClick={() => openChat(null)}><Plus size={14} aria-hidden /> {t('New chat')}</Button>}
          </div>
        </div>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto">
        <div className="max-w-3xl mx-auto px-4 py-6">
          {showHistory ? (
            <section>
              <ul className="divide-y divide-line rounded-xl border border-line bg-card">
                {shownSessions.map((chat) => (
                  <li key={chat.id} className="flex items-center">
                    <button type="button" onClick={() => openChat(chat.id)} aria-current={chat.id === activeSessionId || undefined} className="flex-1 min-w-0 px-4 py-3 text-start hover:bg-soft">
                      <span className={`block truncate text-sm font-medium ${chat.id === activeSessionId ? 'text-brand' : ''}`}><bdi>{chat.title || t('New chat')}</bdi></span>
                      <span className="text-xs text-muted">{day(chat.created_at)}</span>
                    </button>
                    <button type="button" onClick={() => setChatToDelete(chat)} aria-label={t('Delete {name}', { name: chat.title || t('New chat') })} className="m-1.5 p-2.5 rounded-lg text-muted hover:text-bad hover:bg-bad-soft">
                      <Trash2 size={16} />
                    </button>
                  </li>
                ))}
                {sessions.length === 0 && <li className="px-4 py-6 text-sm text-muted text-center">{t('No past chats.')}</li>}
              </ul>
              <Pager {...sessionPager} />
            </section>
          ) : conversation.length === 0 ? (
            <div className="py-6 sm:py-14">
              <h2 className="text-2xl font-bold">{t('Hello {name}, what can I help you find?', { name: user.username })}</h2>
              <p className="mt-2 text-muted">{t('I can search the library, reserve and renew books, and explain the rules. You collect and return books at the desk.')}</p>
              <div className="mt-6 grid sm:grid-cols-2 gap-2">
                {SUGGESTIONS.map((question) => (
                  <button key={question} type="button" disabled={!isOnline} onClick={() => handleSend(t(question))} className="rounded-lg border border-line bg-card px-4 py-3 text-start text-sm hover:border-brand hover:bg-brand-soft disabled:opacity-60">
                    {t(question)}
                  </button>
                ))}
              </div>
            </div>
          ) : <MessageList messages={conversation} status={toolStatus} />}
        </div>
      </div>

      <div className="max-w-3xl w-full mx-auto px-4 pb-4 pt-2 space-y-2">
        {isLost && <Notice>{t('The connection was lost. Trying to connect again…')}</Notice>}
        {uploadStatus && (
          <div role="status" className={`flex items-center gap-2 rounded-lg px-3 py-2 text-sm ${uploadStatus === 'failed' ? 'bg-bad-soft text-bad' : 'bg-soft'}`}>
            <Paperclip size={14} aria-hidden className="shrink-0" />
            <span className="flex-1 min-w-0 break-words">
              {uploadStatus === 'failed' ? uploadError
                : uploadStatus === 'ready' ? t('{name} is ready. You can ask about it now.', { name: activeDocumentName })
                  : t('Reading {name}…', { name: activeDocumentName })}
            </span>
            {['ready', 'failed'].includes(uploadStatus) && (
              <button type="button" onClick={() => setUploadStatus(null)} aria-label={t('Close this message')} className="p-1 rounded"><X size={14} /></button>
            )}
          </div>
        )}
        <ChatInput
          text={draft} onChange={setDraft} onSend={handleSend} disabled={!isOnline || isStreaming || Boolean(toolStatus)}
          onFile={handleFileUpload} onProblem={(problem) => { setUploadStatus('failed'); setUploadError(problem) }}
        />
      </div>
    </div>
  )
}
