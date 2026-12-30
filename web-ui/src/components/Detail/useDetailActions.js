import { useState } from 'react'
import useReferenceActions from '../../hooks/useReferenceActions'
import useCorrectionActions from '../../hooks/useCorrectionActions'
import { useAuthStore } from '../../stores/useAuthStore'
import { hasActionableCorrection } from '../../utils/correctionUtils'
import { removeSeenReference } from '../../utils/api'
import { canDeleteLibraryReferences } from '../Library/libraryModel'
import { deepSearchState, verifiedAuthorsOffer } from './detailModel'

/**
 * All reference actions of the detail page, bound per row for the card:
 * correction decisions (shared with the Corrections overview), deep search,
 * suggest alternative, list moves and remove/undo.
 */
export default function useDetailActions({ checkId, format, canMove }) {
  const refs = useReferenceActions()
  const corrections = useCorrectionActions(checkId)
  const canDeleteFromLibrary = useAuthStore(canDeleteLibraryReferences)
  const [dismissed, setDismissed] = useState({})

  const forRow = row => {
    const { ref, position, id } = row
    const operation = refs.getReferenceSearchOperation(ref, position)
    const state = deepSearchState(operation)
    const searchState = state && !dismissed[operation.operation_id] ? state : null
    const dismiss = () => operation && setDismissed(prev => ({ ...prev, [operation.operation_id]: true }))
    const verifiedAuthors = verifiedAuthorsOffer(row)
    return {
      pending: corrections.correctionPending[id] || false,
      error: corrections.correctionErrors[id] || null,
      canApply: hasActionableCorrection(ref, format, position),
      verifiedAuthors,
      searchState,
      suggestBusy: refs.isSuggesting(id),
      suggestFor: refs.suggestFor?.ref_id === id ? refs.suggestFor : null,
      on: {
        apply: () => corrections.applyAndReverify(row.raw, position),
        // Keep original asks for the user's verdict first (CardActions).
        keep: verdict => corrections.keepOriginal(row.raw, position, id, verdict),
        undoKeep: () => corrections.undoKeepOriginal(row.raw, position, id),
        // Same path as saving the edit dialog: a user edit, verified again.
        takeVerifiedAuthors: () => verifiedAuthors && refs.handleEditMetadata(row.raw, position, { authors: verifiedAuthors }),
        undoCorrection: () => corrections.restoreOriginal(row.raw, position),
        deepSearch: () => refs.handleReverifyAllDatabases(row.raw, position),
        cancel: () => refs.handleCancelReferenceSearch(operation),
        dismissSearch: dismiss,
        verifyAgain: async () => { dismiss(); await refs.handleReverify(row.raw, position) },
        suggest: () => refs.handleSuggestAlt(row.raw, position),
        closeSuggest: () => refs.setSuggestFor(null),
        moveToList: canMove ? destination => refs.handleMoveReviewList(row.raw, position, destination) : null,
      },
    }
  }

  // Check removal and undo do not depend on access to the shared library.
  const remove = async row => {
    const snapshot = await refs.handleRemoveRef(row.raw, row.position)
    if (!snapshot) return null
    if (!canDeleteFromLibrary) return { snapshot, libraryRemoved: false }
    let libraryRemoved = false
    try {
      const response = await removeSeenReference(row.raw)
      libraryRemoved = response.data?.removed === true
    } catch { /* Removal from the check succeeded independently. */ }
    return { snapshot, libraryRemoved }
  }

  return { refs, corrections, forRow, remove, canDeleteFromLibrary }
}
