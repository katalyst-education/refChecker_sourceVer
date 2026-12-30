import { useState, useRef, useEffect, useLayoutEffect, useId } from 'react'
import { useConfigStore } from '../../stores/useConfigStore'
import { useAuthStore } from '../../stores/useAuthStore'
import { useKeyStore } from '../../stores/useKeyStore'
import LLMConfigModal from './LLMConfigModal'
import { logger } from '../../utils/logger'

const modelName = (config) => config.model || config.name || `${config.provider} (default)`

// The dialog has no name field and saves the model as the name. Only a name that
// says more than model and provider (older entries, API) helps to tell entries apart.
const ownName = ({ name, model, provider }) => {
  const rest = [model, provider, 'server environment', 'default'].reduce(
    (text, part) => (part ? text.replace(part.toLowerCase(), '') : text), (name || '').toLowerCase())
  return /[\p{L}\p{N}]/u.test(rest) ? name.trim() : ''
}

const endpointHost = ({ endpoint }) => {
  if (!endpoint) return ''
  try {
    return new URL(endpoint.includes('://') ? endpoint : `http://${endpoint}`).host
  } catch {
    return ''
  }
}

/** Model and name of an entry; its host (or provider) when another entry would read the same. */
const entryLabel = (config, configs) => {
  const model = modelName(config)
  const name = ownName(config)
  const twins = configs.filter(other => other.id !== config.id && modelName(other) === model)
  const parts = name.toLowerCase().includes(model.toLowerCase()) ? [name] : [model, name]
  if (twins.length && (!name || twins.some(other => ownName(other) === name))) {
    parts.push(endpointHost(config) || config.provider)
  }
  return { text: parts.filter(Boolean).join(' · '), hasTwin: twins.length > 0 }
}

const entryLabels = (configs) => {
  const labels = configs.map(config => [config.id, entryLabel(config, configs)])
  const counts = new Map()
  for (const [, { text }] of labels) counts.set(text, (counts.get(text) || 0) + 1)
  // Use the profile ID rather than endpoint paths or query strings, which may contain secrets.
  return new Map(labels.map(([id, label]) => [id, counts.get(label.text) > 1
    ? { ...label, text: `#${id} · ${label.text}`, hasTwin: true }
    : label]))
}

/**
 * LLM configuration selector with dropdown
 * @param {Object} props
 * @param {string} props.mode - extraction | chat | summarize | references
 * @param {string} props.labelledBy - id of the heading that names the selector
 */
export default function LLMSelector({ mode = 'extraction', labelledBy }) {
  const {
    configs,
    selectedConfigId,
    selectedExtractionConfigId,
    selectedChatConfigId,
    selectedSummaryConfigId,
    selectedReferencesConfigId,
    selectConfig,
    selectExtractionConfig,
    selectChatConfig,
    selectSummaryConfig,
    selectReferencesConfig,
    deleteConfig,
    isLoading,
  } = useConfigStore()
  const multiuser = useAuthStore(state => state.multiuser)
  // Subscribe to the actual `keys` map (not the stable `hasKey` function
  // reference) so this component re-renders whenever a key is added/removed
  // in another part of the UI (e.g. saving a key in LLMConfigModal).
  const browserKeys = useKeyStore(state => state.keys)
  const hasKeyInBrowser = (id) => Boolean(browserKeys[id])
  const isChatMode = mode === 'chat'
  const isSummaryMode = mode === 'summarize'
  const isReferencesMode = mode === 'references'
  const visibleConfigs = configs
  const activeSelectedId = isChatMode
      ? (selectedChatConfigId || selectedExtractionConfigId || selectedConfigId)
      // Summarize and reference texts fall back through the chat selection, then
      // extraction/default, mirroring getSelectedSummaryConfig (R34).
      : isSummaryMode || isReferencesMode
        ? ((isSummaryMode ? selectedSummaryConfigId : selectedReferencesConfigId) || selectedChatConfigId || selectedExtractionConfigId || selectedConfigId)
        : (selectedExtractionConfigId || selectedConfigId)

  // A config is "valid" (selectable) if it has a key:
  //   single-user: has_key flag from DB
  //   multi-user: the current tab has a key for that provider
  const configHasKey = (config) => {
    if (!config) return false
    if (['vllm', 'lmstudio'].includes(config.provider)) return true
    if (config.key_source === 'environment' || config.env_key_available) return true
    if (hasKeyInBrowser(`llm:${config.id}`)) return true
    if (hasKeyInBrowser(config.provider)) return true
    if (multiuser) return false
    return !!config.has_key || configs.some(existing => (
      existing.provider === config.provider && existing.has_key
    ))
  }
  const [isOpen, setIsOpen] = useState(false)
  const [showModal, setShowModal] = useState(false)
  const [editConfig, setEditConfig] = useState(null)
  const [confirmingDeleteId, setConfirmingDeleteId] = useState(null)
  const [menuStyle, setMenuStyle] = useState(null)
  const [hoveredConfigId, setHoveredConfigId] = useState(null)
  const dropdownRef = useRef(null)
  const triggerRef = useRef(null)
  const menuRef = useRef(null)
  const valueId = useId()
  const isMenuShown = isOpen && menuStyle !== null

  const selectedConfig = visibleConfigs.find(c => c.id === activeSelectedId && configHasKey(c))

  const labels = entryLabels(visibleConfigs)
  const selectedLabel = selectedConfig && labels.get(selectedConfig.id)

  // Find a keyless config for the same provider to use as prefill when creating new configs
  const findPrefillConfig = () => {
    const keylessConfigs = visibleConfigs.filter(c => !configHasKey(c))
    return keylessConfigs.length > 0 ? keylessConfigs[0] : null
  }

  // Close dropdown when clicking outside
  useEffect(() => {
    const handleClickOutside = (e) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target)) {
        setIsOpen(false)
        setConfirmingDeleteId(null)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  // Before the next key press: position the menu, then focus it (below).
  useLayoutEffect(() => {
    if (!isOpen) return undefined

    const updateMenuPosition = () => {
      const rect = dropdownRef.current?.getBoundingClientRect()
      if (!rect) return

      const viewportPadding = 16
      const availableBelow = window.innerHeight - rect.bottom - viewportPadding
      const availableAbove = rect.top - viewportPadding
      const openAbove = availableBelow < 220 && availableAbove > availableBelow
      const menuMaxHeight = Math.min(320, openAbove ? availableAbove : availableBelow)

      setMenuStyle({
        position: 'fixed',
        left: `${rect.left}px`,
        top: openAbove ? 'auto' : `${rect.bottom + 4}px`,
        bottom: openAbove ? `${window.innerHeight - rect.top + 4}px` : 'auto',
        width: `${rect.width}px`,
        maxHeight: `${menuMaxHeight}px`,
        zIndex: 1000,
      })
    }

    updateMenuPosition()
    window.addEventListener('resize', updateMenuPosition)
    window.addEventListener('scroll', updateMenuPosition, true)
    return () => {
      window.removeEventListener('resize', updateMenuPosition)
      window.removeEventListener('scroll', updateMenuPosition, true)
    }
  }, [isOpen])

  // Start on the current entry, also after an entry was deleted.
  useLayoutEffect(() => {
    if (!isMenuShown) return
    const menu = menuRef.current
    const target = menu.querySelector('[aria-current]') || menu.querySelector('button')
    target.focus()
  }, [isMenuShown, configs.length])

  // The dialog returns the focus to the element that had it, so the trigger comes first.
  const closeMenu = () => {
    triggerRef.current?.focus()
    setIsOpen(false)
    setConfirmingDeleteId(null)
  }

  const handleKeyDown = (e) => {
    if (!isMenuShown) return
    if (e.key === 'Escape') {
      // Escape on the document closes the settings page.
      e.stopPropagation()
      closeMenu()
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      const entries = [...menuRef.current.querySelectorAll('[data-menu-entry]')]
      const index = entries.findIndex(entry => entry.parentElement.contains(e.target))
      entries[(index + (e.key === 'ArrowDown' ? 1 : -1) + entries.length) % entries.length]?.focus()
    }
  }

  const handleBlur = (e) => {
    if (isOpen && e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) {
      setIsOpen(false)
      setConfirmingDeleteId(null)
    }
  }

  const handleSelect = (config) => {
    closeMenu()
    if (!configHasKey(config)) {
      setEditConfig(config)
      setShowModal(true)
      return
    }
    logger.info('LLMSelector', `Selected config ${config.id}`)
    if (isChatMode) {
      selectChatConfig(config.id)
    } else if (isSummaryMode) {
      selectSummaryConfig(config.id)
    } else if (isReferencesMode) {
      selectReferencesConfig(config.id)
    } else if (selectExtractionConfig) {
      selectExtractionConfig(config.id)
    } else {
      selectConfig(config.id)
    }
  }

  // The confirm buttons disappear; keep the focus in their row.
  const focusRow = (e) => e.currentTarget.closest('li').querySelector('[data-menu-entry]').focus()

  const handleDeleteClick = (e, id) => {
    e.stopPropagation()
    setConfirmingDeleteId(id)
  }

  const handleConfirmDelete = async (e, id) => {
    e.stopPropagation()
    focusRow(e)
    try {
      await deleteConfig(id)
      logger.info('LLMSelector', `Deleted config ${id}`)
    } catch (error) {
      logger.error('LLMSelector', 'Failed to delete config', error)
    }
    setConfirmingDeleteId(null)
  }

  const handleCancelDelete = (e) => {
    e.stopPropagation()
    focusRow(e)
    setConfirmingDeleteId(null)
  }

  return (
    <div className="relative" ref={dropdownRef} onKeyDown={handleKeyDown} onBlur={handleBlur}>
      {/* Dropdown trigger */}
      <button
        ref={triggerRef}
        type="button"
        aria-expanded={isOpen}
        aria-labelledby={labelledBy ? `${labelledBy} ${valueId}` : undefined}
        onClick={() => {
          setIsOpen(!isOpen)
          setConfirmingDeleteId(null)
        }}
        className="w-full flex items-center justify-between px-3 py-2 rounded-lg border transition-colors cursor-pointer"
        style={{
          backgroundColor: 'var(--color-bg-primary)',
          borderColor: 'var(--color-border)',
          color: 'var(--color-text-primary)',
        }}
        disabled={isLoading}
      >
        <span id={valueId} className="min-w-0 text-left [overflow-wrap:anywhere]">
          {selectedConfig ? (
            <span className="font-medium">{selectedLabel.hasTwin ? selectedLabel.text : modelName(selectedConfig)}</span>
          ) : (
            <span style={{ color: 'var(--color-text-muted)' }}>
              {isLoading ? 'Loading...' : 'No LLM configured'}
            </span>
          )}
        </span>
        <svg 
          className={`w-4 h-4 shrink-0 transition-transform ${isOpen ? 'rotate-180' : ''}`}
          fill="none" 
          viewBox="0 0 24 24" 
          stroke="currentColor"
        >
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
        </svg>
      </button>

      {/* Dropdown menu */}
      {isMenuShown && (
        <div 
          ref={menuRef}
          role="group"
          aria-labelledby={labelledBy}
          tabIndex={-1}
          className="flex flex-col rounded-lg border shadow-lg overflow-hidden"
          style={{
            backgroundColor: 'var(--color-bg-primary)',
            borderColor: 'var(--color-border)',
            ...menuStyle,
          }}
        >
          {/* Existing configs */}
          <ul className="min-h-0 overflow-y-auto">
            {visibleConfigs.length === 0 ? (
              <li
                className="px-3 py-2 text-sm"
                style={{ color: 'var(--color-text-muted)' }}
              >
                No configurations
              </li>
            ) : (
              visibleConfigs.map(config => {
                const selectable = configHasKey(config)
                const label = labels.get(config.id).text
                return (
                <li
                  key={config.id}
                  className="flex items-center justify-between pr-3 cursor-pointer transition-colors"
                  style={{
                    backgroundColor: config.id === activeSelectedId 
                      ? 'var(--color-bg-tertiary)' 
                      : hoveredConfigId === config.id
                        ? 'var(--color-bg-secondary)'
                        : 'transparent',
                  }}
                  onMouseEnter={() => setHoveredConfigId(config.id)}
                  onMouseLeave={() => setHoveredConfigId(prev => (prev === config.id ? null : prev))}
                >
                  <button
                    type="button"
                    data-menu-entry
                    aria-current={config.id === selectedConfig?.id ? 'true' : undefined}
                    className="no-hover-fx flex-1 min-w-0 px-3 py-2 text-left cursor-pointer"
                    onClick={() => handleSelect(config)}
                  >
                    <span
                      className="block font-medium [overflow-wrap:anywhere]"
                      style={{ color: 'var(--color-text-primary)' }}
                    >
                      {label}
                    </span>
                    <span
                      className="block text-xs [overflow-wrap:anywhere]"
                      style={{ color: 'var(--color-text-secondary)' }}
                    >
                      {config.provider}{config.model ? ` / ${config.model}` : ''}
                      {config.key_source === 'environment' ? ' / server env key' : ''}
                      {!selectable ? ' / key needed' : ''}
                      {['vllm', 'lmstudio'].includes(config.provider) ? ' / local' : ''}
                    </span>
                  </button>
                  <div className="flex items-center gap-1">
                    {confirmingDeleteId === config.id ? (
                      <div
                        className="flex items-center gap-1 px-1 py-0.5 rounded-lg"
                        style={{ backgroundColor: 'var(--color-error-bg)' }}
                      >
                        <button
                          onClick={(e) => handleConfirmDelete(e, config.id)}
                          className="p-1 rounded transition-colors"
                          style={{ color: 'var(--color-error)' }}
                          onMouseEnter={(e) => {
                            e.currentTarget.style.backgroundColor = 'var(--color-error)'
                            e.currentTarget.style.color = 'white'
                          }}
                          onMouseLeave={(e) => {
                            e.currentTarget.style.backgroundColor = 'transparent'
                            e.currentTarget.style.color = 'var(--color-error)'
                          }}
                          title="Confirm delete"
                          aria-label={`Confirm delete ${label}`}
                        >
                          <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
                          </svg>
                        </button>
                        <button
                          autoFocus
                          onClick={handleCancelDelete}
                          className="p-1 rounded transition-colors"
                          style={{ color: 'var(--color-text-secondary)' }}
                          onMouseEnter={(e) => {
                            e.currentTarget.style.backgroundColor = 'var(--color-bg-tertiary)'
                          }}
                          onMouseLeave={(e) => {
                            e.currentTarget.style.backgroundColor = 'transparent'
                          }}
                          title="Cancel"
                        >
                          <svg className="w-3.5 h-3.5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
                          </svg>
                        </button>
                      </div>
                    ) : config.is_environment ? null : (
                      <>
                        <button
                          onClick={(e) => {
                            e.stopPropagation()
                            closeMenu()
                            setEditConfig(config)
                            setShowModal(true)
                          }}
                          className="p-1 rounded transition-colors cursor-pointer"
                          style={{ color: 'var(--color-text-secondary)' }}
                          onMouseEnter={(e) => {
                            e.currentTarget.style.backgroundColor = 'var(--color-accent)'
                            e.currentTarget.style.color = 'white'
                          }}
                          onMouseLeave={(e) => {
                            e.currentTarget.style.backgroundColor = 'transparent'
                            e.currentTarget.style.color = 'var(--color-text-secondary)'
                          }}
                          title="Edit configuration"
                          aria-label={`Edit configuration ${label}`}
                        >
                          <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" />
                          </svg>
                        </button>
                        <button
                          onClick={(e) => handleDeleteClick(e, config.id)}
                          className="p-1 rounded transition-colors cursor-pointer"
                          style={{ color: 'var(--color-error)' }}
                          onMouseEnter={(e) => {
                            e.currentTarget.style.backgroundColor = 'var(--color-error-bg)'
                          }}
                          onMouseLeave={(e) => {
                            e.currentTarget.style.backgroundColor = 'transparent'
                          }}
                          title="Delete configuration"
                          aria-label={`Delete configuration ${label}`}
                        >
                          <svg className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
                          </svg>
                        </button>
                      </>
                    )}
                  </div>
                </li>
                )
              })
            )}
          </ul>

          {/* Add new config button */}
          <div 
            className="shrink-0 border-t"
            style={{ borderColor: 'var(--color-border)' }}
          >
            <button
              data-menu-entry
              onClick={() => {
                closeMenu()
                setEditConfig(null)
                setShowModal(true)
              }}
              className="w-full flex items-center px-3 py-2 text-sm transition-colors cursor-pointer"
              style={{ color: 'var(--color-accent)' }}
              onMouseEnter={(e) => {
                e.currentTarget.style.backgroundColor = 'var(--color-bg-secondary)'
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.backgroundColor = 'transparent'
              }}
            >
              <svg className="w-4 h-4 mr-2" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 4v16m8-8H4" />
              </svg>
              Add LLM Configuration
            </button>
          </div>
        </div>
      )}

      {/* Add/Edit Modal */}
      <LLMConfigModal 
        isOpen={showModal} 
        onClose={() => {
          setShowModal(false)
          setEditConfig(null)
        }}
        editConfig={editConfig}
        // Filling in an entry changes it for every task that uses it.
        prefillConfig={!editConfig && mode === 'extraction' ? findPrefillConfig() : null}
        selectionMode={mode}
      />
    </div>
  )
}


