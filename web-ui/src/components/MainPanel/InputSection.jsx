import { useEffect, useId, useRef, useState } from 'react'
import FileDropZone from './FileDropZone'
import BulkInputZone from './BulkInputZone'
import FolderTarget from '../Start/FolderTarget'
import StartAttachments from '../Attachments/StartAttachments'
import { ArrowRightIcon, LayersIcon, TextAlignLeftIcon, UploadIcon } from '../Start/StartIcons'
import { useCheckStore } from '../../stores/useCheckStore'
import { useConfigStore } from '../../stores/useConfigStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useKeyStore } from '../../stores/useKeyStore'
import { useRefusedReferenceFiles } from '../../stores/useRefusedReferenceFiles'
import { useShallow } from 'zustand/react/shallow'
import { useFileUpload } from '../../hooks/useFileUpload'
import * as api from '../../utils/api'
import { logger } from '../../utils/logger'
import { appendReferenceFiles } from '../../utils/referenceFiles'
import { preferredDroppedFile } from '../../utils/uploadFiles'
import { parseBulkSources, refusedBulkLines } from '../../utils/paperSources'
import { providerRequiresKey } from '../../utils/llmProviders'
import { getConfigApiKey } from '../../utils/savedCheckLlm'

const MODES = [
  { id: 'file', label: 'Upload file', Icon: UploadIcon },
  { id: 'text', label: 'Paste text', Icon: TextAlignLeftIcon },
  { id: 'bulk', label: 'Bulk', Icon: LayersIcon },
]

function extractionModelLabel(config) {
  if (!config) return 'none (heuristic extraction)'
  return [config.provider, config.model].filter(Boolean).join(' / ') || config.name || 'configured model'
}

const wordCount = (text) => (text.trim().match(/\S+/g) || []).length

function hasCheckSession(check) {
  return typeof check?.session_id === 'string' && check.session_id.trim().length > 0
    && Number.isInteger(check.check_id) && check.check_id > 0
}

function startErrorMessage(error) {
  const status = error?.response?.status
  // A lost response or server error does not prove that no scan was created.
  const beforeRetry = ' Check Recent checks before trying again.'
  const detail = error?.response?.data?.detail
  if ((status === 403 || status === 409 || status === 413) && typeof detail === 'string') return detail
  if (status === 405) return 'Starting checks is not allowed on this server.'
  if (status === 429) return 'Too many checks are running. Wait for a check to finish or submit fewer documents.'
  if (status >= 500) return 'The server returned an error.' + beforeRetry
  if (!status && error?.request) return 'The connection was interrupted.' + beforeRetry
  if (!status) return 'The start could not be confirmed.' + beforeRetry
  return 'Check your input and try again.'
}

/**
 * Input card of the start page (Figma 47:699 / 150:4790 / 150:6152):
 * contained tabs for upload, pasted text and bulk, with the submit column.
 */
export default function InputSection({ uploadFolder, onCancelFolderUpload, onFolderUploadStarted }) {
  const [inputMode, setInputMode] = useState('file') // file, text, bulk
  const [targetFolderId, setTargetFolderId] = useState(null)
  const tabIds = useId()
  const tabRefs = useRef({})
  const [textValue, setTextValue] = useState('')
  const [referenceFiles, setReferenceFiles] = useState([])
  const [bulkUrls, setBulkUrls] = useState('')
  const [bulkFiles, setBulkFiles] = useState([])
  const [bulkMode, setBulkMode] = useState('files') // files or urls
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [startError, setStartError] = useState(null)
  const [refusedLines, setRefusedLines] = useState(null)
  const inputRef = useRef(null)
  const submittingRef = useRef(false)
  const { startCheck } = useCheckStore(useShallow(s => ({ startCheck: s.startCheck })))
  
  const { getSelectedExtractionConfig, getSelectedConfig } = useConfigStore()
  const { selectCheck } = useHistoryStore()
  
  const fileUpload = useFileUpload({ disabled: isSubmitting })

  // Drag-drop on the whole window + "Open With → SourceVerifier" from the OS
  // both stage a file via this event. Only the Check button starts a check.
  useEffect(() => {
    const onOpenFile = (e) => {
      // Do not change the draft or queue a second POST during a pending start.
      if (submittingRef.current || inputRef.current?.closest('[hidden]')) return
      const f = e.detail?.file
      if (!f) return
      setInputMode('file')
      fileUpload.handleFile(f)
    }
    window.addEventListener('refchecker:open-file', onOpenFile)

    return () => {
      window.removeEventListener('refchecker:open-file', onOpenFile)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const submitStart = async (request, applyAcceptedStart, describeRefusal = () => null) => {
    if (submittingRef.current) return
    submittingRef.current = true
    setIsSubmitting(true)
    setStartError(null)
    setRefusedLines(null)
    const { selectedCheckId, selectedBatchId } = useHistoryStore.getState()

    let accepted
    try {
      accepted = await request()
    } catch (error) {
      logger.error('InputSection', 'Could not start the check', error?.message)
      if (inputRef.current) {
        const refused = describeRefusal(error)
        setRefusedLines(refused)
        setStartError(refused ? 'The server refused these lines:' : startErrorMessage(error))
      }
      return
    } finally {
      submittingRef.current = false
      if (inputRef.current) setIsSubmitting(false)
    }

    // A delayed success still represents a real scan. Keep it in history
    // without replacing a view the user has since navigated to.
    const selection = useHistoryStore.getState()
    const ownsView = !!inputRef.current && !inputRef.current.closest('[hidden]')
      && (selection.selectedCheckId ?? -1) === (selectedCheckId ?? -1)
      && selection.selectedBatchId === selectedBatchId
    applyAcceptedStart(accepted, ownsView)
  }

  const handleSubmit = async () => {
    // Validate input
    if (inputMode === 'file' && !fileUpload.file) {
      logger.warn('InputSection', 'No file selected')
      return
    }
    if (inputMode === 'text' && !textValue.trim()) {
      logger.warn('InputSection', 'No text provided')
      return
    }

    await submitStart(async () => {
      // Get selected LLM configs
      const config = getSelectedExtractionConfig?.() || getSelectedConfig()
      
      // Build form data
      const formData = new FormData()
      formData.append('source_type', inputMode === 'file' ? 'file' : 'text')
      
      if (inputMode === 'file') {
        formData.append('file', fileUpload.file)
        const folderId = uploadFolder?.id ?? targetFolderId
        if (folderId != null) formData.append('target_folder_id', String(folderId))
      } else {
        formData.append('source_text', textValue)
      }
      appendReferenceFiles(formData, referenceFiles)

      // Add LLM config
      if (config) {
        formData.append('llm_config_id', config.id.toString())
        formData.append('llm_provider', config.provider)
        if (config.model) {
          formData.append('llm_model', config.model)
        }
        formData.append('use_llm', 'true')
      } else {
        formData.append('use_llm', 'false')
      }

      // Attach per-tab API keys from the in-memory browser store.
      const keyStore = useKeyStore.getState()
      const llmKey = getConfigApiKey(keyStore, config)
      if (llmKey) formData.append('api_key', llmKey)
      else if (config && !config.has_key && providerRequiresKey(config.provider)) {
        logger.warn('InputSection', `No API key for provider '${config.provider}'. LLM features may be unavailable.`)
      }
      const ssKey = keyStore.getKey('semantic_scholar')
      if (ssKey) formData.append('semantic_scholar_api_key', ssKey)
      const googleBooksKey = keyStore.getKey('google_books')
      if (googleBooksKey) formData.append('google_books_api_key', googleBooksKey)
      const springerNatureKey = keyStore.getKey('springer_nature')
      if (springerNatureKey) formData.append('springer_nature_api_key', springerNatureKey)
      const paperclipKey = keyStore.getKey('paperclip')
      if (paperclipKey) formData.append('paperclip_api_key', paperclipKey)

      logger.info('Check', 'Initiating check request', { 
        mode: inputMode, 
        llm: config?.provider,
        model: config?.model,
        hasApiKey: !!(llmKey || config?.has_key),
        source: inputMode === 'file' ? fileUpload.file?.name : 'pasted text'
      })

      // Determine the source for display
      const displaySource = inputMode === 'file' ? fileUpload.file?.name : 'Pasted text'
      
      // Map inputMode to sourceType
      const sourceType = inputMode === 'file' ? 'file' : 'text'
      
      // For file uploads, the filename becomes the paper title
      const displayTitle = inputMode === 'file' ? fileUpload.file?.name : null

      // Start the check
      logger.info('API', 'Sending POST /api/check')
      const response = await api.startCheck(formData)
      if (!hasCheckSession(response.data)) throw new Error('Invalid check start response')
      return { data: response.data, config, displaySource, sourceType, displayTitle }
    }, ({ data, config, displaySource, sourceType, displayTitle }, ownsView) => {
      const { session_id, check_id, message } = data
      if (ownsView && uploadFolder) onFolderUploadStarted?.(uploadFolder.id)
      
      logger.info('API', 'Check started successfully', { session_id, check_id, message })
      setReferenceFiles([])
      if (data.attachments?.rejected?.length) useRefusedReferenceFiles.getState().report(check_id, data.attachments.rejected)

      // Initialize check state with the check_id, source, sourceType, and title
      if (ownsView) startCheck(session_id, check_id, displaySource, sourceType, displayTitle)
      else useCheckStore.getState().registerSession(session_id, check_id)

      // IMPORTANT: Add to history IMMEDIATELY so WebSocket updates have a target
      // This prevents race conditions where messages arrive before fetchHistory completes
      const { addToHistory } = useHistoryStore.getState()
      addToHistory({
        id: check_id,
        paper_title: displayTitle || displaySource,
        paper_source: displaySource,
        source_type: sourceType,
        custom_label: null,
        timestamp: new Date().toISOString(),
        total_refs: 0,
        errors_count: 0,
        warnings_count: 0,
        unverified_count: 0,
        llm_provider: config?.provider || null,
        llm_model: config?.model || null,
        llm_config_id: config?.id ?? null,
        status: 'in_progress',
        session_id: session_id,
      })
      
      // Select the current check in history so user can navigate away and back
      if (ownsView) selectCheck(check_id)
    })
  }

  const handleBulkSubmit = async () => {
    // Validate input
    if (bulkMode === 'urls') {
      const { sources, problems } = parseBulkSources(bulkUrls)
      if (sources.length === 0 || problems.length > 0) {
        logger.warn('InputSection', 'Bulk URL list is empty or has invalid lines')
        return
      }
    } else if (bulkMode === 'files' && bulkFiles.length === 0) {
      logger.warn('InputSection', 'No files selected for bulk check')
      return
    }

    await submitStart(async () => {
      const config = getSelectedExtractionConfig?.() || getSelectedConfig()
      const keyStore = useKeyStore.getState()
      const llmKey = getConfigApiKey(keyStore, config)
      const ssKey = keyStore.getKey('semantic_scholar')
      const googleBooksKey = keyStore.getKey('google_books')
      const springerNatureKey = keyStore.getKey('springer_nature')
      const paperclipKey = keyStore.getKey('paperclip')
      
      let response
      
      if (bulkMode === 'urls') {
        const urls = parseBulkSources(bulkUrls).sources

        response = await api.startBatchCheck({
          urls,
          batch_label: urls.length === 1 ? urls[0] : `Batch of ${urls.length} papers`,
          llm_config_id: config?.id,
          llm_provider: config?.provider || 'anthropic',
          llm_model: config?.model,
          use_llm: !!config,
          api_key: llmKey,
          semantic_scholar_api_key: ssKey,
          paperclip_api_key: paperclipKey,
          ...(googleBooksKey ? { google_books_api_key: googleBooksKey } : {}),
          ...(springerNatureKey ? { springer_nature_api_key: springerNatureKey } : {}),
        })
      } else {
        // File batch
        const formData = new FormData()
        bulkFiles.forEach(file => formData.append('files', file))
        const folderId = uploadFolder?.id ?? targetFolderId
        if (folderId != null) formData.append('target_folder_id', String(folderId))
        formData.append('batch_label', bulkFiles.length === 1 ? bulkFiles[0].name : `Batch of ${bulkFiles.length} files`)
        if (config) {
          formData.append('llm_config_id', config.id.toString())
          formData.append('llm_provider', config.provider)
          if (config.model) formData.append('llm_model', config.model)
          formData.append('use_llm', 'true')
        } else {
          formData.append('use_llm', 'false')
        }
        if (llmKey) formData.append('api_key', llmKey)
        if (ssKey) formData.append('semantic_scholar_api_key', ssKey)
        if (googleBooksKey) formData.append('google_books_api_key', googleBooksKey)
        if (springerNatureKey) formData.append('springer_nature_api_key', springerNatureKey)
        if (paperclipKey) formData.append('paperclip_api_key', paperclipKey)

        response = await api.startBatchFileCheck(formData)
      }

      const checks = response.data?.checks
      if (!Array.isArray(checks) || !checks.length || !checks.every(hasCheckSession)) {
        throw new Error('Invalid batch start response')
      }
      return { data: response.data, config }
    }, ({ data, config }, ownsView) => {
      const { batch_id, batch_label, checks } = data
      if (ownsView && uploadFolder) onFolderUploadStarted?.(uploadFolder.id)
      
      logger.info('Batch', `Started batch ${batch_id} with ${checks.length} papers`)

      // Register all sessions for WebSocket connections
      const { registerSession } = useCheckStore.getState()
      for (const check of checks) {
        registerSession(check.session_id, check.check_id)
      }

      // Add all checks to history immediately
      const { addToHistory } = useHistoryStore.getState()
      for (const check of checks) {
        addToHistory({
          id: check.check_id,
          paper_title: check.source,
          paper_source: check.source,
          source_type: bulkMode === 'urls' ? 'url' : 'file',
          custom_label: null,
          timestamp: new Date().toISOString(),
          total_refs: 0,
          errors_count: 0,
          warnings_count: 0,
          unverified_count: 0,
          llm_provider: config?.provider || null,
          llm_model: config?.model || null,
          llm_config_id: config?.id ?? null,
          status: 'in_progress',
          session_id: check.session_id,
          batch_id: batch_id,
          batch_label: batch_label,
        })
      }

      // Select the first check and set it as the active check display
      if (ownsView) {
        const [first] = checks
        selectCheck(first.check_id)
        startCheck(first.session_id, first.check_id, first.source, bulkMode === 'urls' ? 'url' : 'file', null)
        setBulkUrls('')
        setBulkFiles([])
      }
    }, error => (bulkMode === 'urls' ? refusedBulkLines(error, bulkUrls) : null))
  }

  // Drops on the outer card (outside the dedicated zones) reach this handler.
  const handleBannerDragOver = (e) => {
    // macOS Tauri webview reports drags via
    // 'public.file-url' / 'NSFilenamesPboardType' rather than 'Files',
    // and pre-drop dataTransfer.types is sometimes empty. preventDefault
    // is required on dragover or the browser refuses the drop entirely.
    const types = Array.from(e.dataTransfer?.types || [])
    const looksLikeFile = types.length === 0 || types.some(t => {
      const lo = String(t).toLowerCase()
      return lo === 'files' || lo.includes('file-url') || lo.includes('filenames') || lo.includes('uri-list')
    })
    if (!looksLikeFile) return
    e.preventDefault()
    try { e.dataTransfer.dropEffect = 'copy' } catch { /* read-only on some webviews */ }
  }
  const handleBannerDrop = (e) => {
    const file = preferredDroppedFile(Array.from(e.dataTransfer?.files || []))
    if (!file) return
    e.preventDefault()
    e.stopPropagation()
    if (submittingRef.current) return
    if (inputMode === 'file') {
      fileUpload.handleFile(file)
      return
    }
    window.dispatchEvent(new CustomEvent('refchecker:open-file', {
      detail: { file, sourceLabel: file.name },
    }))
  }

  const modes = MODES.filter((mode) => !uploadFolder || mode.id !== 'text')
  const selectMode = (id) => { if (!isSubmitting) setInputMode(id) }
  const onTabKey = (event) => {
    const index = modes.findIndex((mode) => mode.id === inputMode)
    const next = event.key === 'ArrowRight' ? modes[(index + 1) % modes.length]
      : event.key === 'ArrowLeft' ? modes[(index - 1 + modes.length) % modes.length]
        : event.key === 'Home' ? modes[0] : event.key === 'End' ? modes[modes.length - 1] : null
    if (!next || isSubmitting) return
    event.preventDefault()
    setInputMode(next.id)
    tabRefs.current[next.id]?.focus()
  }
  const config = getSelectedExtractionConfig?.() || getSelectedConfig?.()
  const bulkSources = parseBulkSources(bulkUrls)
  const bulkUrlCount = bulkSources.sources.length
  const isBulk = inputMode === 'bulk'
  const submitLabel = !isBulk ? 'Check references'
    : bulkMode === 'urls' ? `Check ${bulkUrlCount} ${bulkUrlCount === 1 ? 'paper' : 'papers'}`
      : `Check ${bulkFiles.length} ${bulkFiles.length === 1 ? 'file' : 'files'}`
  const submitDisabled = isSubmitting || (isBulk
    ? (bulkMode === 'urls' ? bulkUrlCount === 0 || bulkSources.problems.length > 0 : bulkFiles.length === 0)
    : (inputMode === 'file' ? !fileUpload.file : !textValue.trim()))
  const folderField = (
    <FolderTarget value={targetFolderId} onChange={setTargetFolderId} lockedFolder={uploadFolder} disabled={isSubmitting} />
  )
  const attachments = <StartAttachments draft={referenceFiles} onChange={setReferenceFiles} disabled={isSubmitting} />
  const words = wordCount(textValue)

  return (
    <section ref={inputRef} className="sv-input" aria-label="Check a document" onDragOver={handleBannerDragOver} onDrop={handleBannerDrop}>
      {uploadFolder && (
        <div className="sv-input__folder">
          <p>Upload to folder: <strong>{uploadFolder.name}</strong>. Only completed checks will be added to this folder.</p>
          <button type="button" className="no-hover-fx sv-link" disabled={isSubmitting} onClick={onCancelFolderUpload}>Back to My folders</button>
        </div>
      )}
      <div className="sv-tabs" role="tablist" aria-label="How to add the document" onKeyDown={onTabKey}>
        {modes.map(({ id, label, Icon }) => (
          <button key={id} type="button" role="tab" id={tabIds + id} ref={(node) => { tabRefs.current[id] = node }}
            className="no-hover-fx sv-tabs__tab" aria-selected={inputMode === id} aria-controls={tabIds + 'panel'}
            tabIndex={inputMode === id ? 0 : -1} disabled={isSubmitting && inputMode !== id} onClick={() => selectMode(id)}>
            <Icon size={15} />{label}
          </button>
        ))}
      </div>

      <div className="sv-input__body" role="tabpanel" id={tabIds + 'panel'} aria-labelledby={tabIds + inputMode}>
        <div className="sv-input__area">
          {inputMode === 'file' && (
            <>
              <FileDropZone
                file={fileUpload.file}
                isDragging={fileUpload.isDragging}
                error={fileUpload.error}
                onDragEnter={fileUpload.handleDragEnter}
                onDragLeave={fileUpload.handleDragLeave}
                onDragOver={fileUpload.handleDragOver}
                onDrop={fileUpload.handleDrop}
                onFileSelect={fileUpload.handleInputChange}
                onClear={fileUpload.clearFile}
                disabled={isSubmitting}
              />
              {attachments}
              {(fileUpload.file || uploadFolder) && folderField}
            </>
          )}

          {inputMode === 'text' && (
            <>
              <div className="sv-paste">
                <textarea
                  className="sv-textarea sv-paste__textarea"
                  aria-label="Pasted text"
                  value={textValue}
                  onChange={(e) => setTextValue(e.target.value)}
                  placeholder="Paste the document or its bibliography here…"
                  disabled={isSubmitting}
                />
                <span className="sv-paste__fade" aria-hidden="true" />
              </div>
              <div className="sv-input__info">
                <span>About {words.toLocaleString('en-US')} {words === 1 ? 'word' : 'words'} pasted</span>
                <span>References are found in the text automatically. You don’t need to cut out the reference list.</span>
                <span className="sv-input__spacer" />
                <button type="button" className="no-hover-fx sv-link" disabled={isSubmitting || !textValue} onClick={() => setTextValue('')}>Clear</button>
              </div>
              {attachments}
            </>
          )}

          {inputMode === 'bulk' && (
            <BulkInputZone
              bulkMode={bulkMode}
              setBulkMode={setBulkMode}
              filesOnly={!!uploadFolder}
              bulkUrls={bulkUrls}
              setBulkUrls={setBulkUrls}
              bulkFiles={bulkFiles}
              setBulkFiles={setBulkFiles}
              disabled={isSubmitting}
              folderField={bulkMode === 'files' || uploadFolder ? folderField : null}
            />
          )}
        </div>

        <div className="sv-input__submit">
          <p className="sv-input__model">Extraction model: {extractionModelLabel(config)}</p>
          {startError && <div className="sv-input__error" role="alert">
            <p>Could not start the check. {startError}</p>
            {refusedLines && <ul aria-label="Lines the server refused">
              {refusedLines.map((item, i) => <li key={i}>{item.line ? 'Line ' + item.line + ': ' : ''}“{item.value}” – {item.reason}</li>)}
            </ul>}
          </div>}
          <button type="button" className="no-hover-fx sv-button sv-button--primary sv-input__button" aria-busy={isSubmitting || undefined}
            disabled={submitDisabled} onClick={isBulk ? handleBulkSubmit : handleSubmit}>
            {isSubmitting ? 'Starting…' : submitLabel}<ArrowRightIcon size={16} />
          </button>
        </div>
      </div>
    </section>
  )
}
