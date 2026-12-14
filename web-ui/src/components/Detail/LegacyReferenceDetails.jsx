import ReferenceCard from '../ReferenceCard/ReferenceCard'
import { ReferenceRowActions } from '../MainPanel/ReferenceActionsBar'
import { referenceRowIdentity } from '../../utils/referenceIdentity'

/**
 * The previous full reference card and its row tools (re-verify, search all
 * databases, edit metadata, authenticated browser, move, export, author and
 * venue profiles). The frames do not draw them; they stay in the info sheet.
 */
export default function LegacyReferenceDetails({ row, refs, lists, canMove, isComplete, total }) {
  const ident = referenceRowIdentity(row.raw, row.position)
  return (
    <div className="sv-legacy">
      <ReferenceCard reference={{ ...row.ref, status: row.ref.status }} index={row.raw.index ?? row.position}
        displayIndex={row.position} totalRefs={total} isCheckComplete={isComplete} />
      {refs.selectedCheckId && (
        <ReferenceRowActions reference={row.raw} displayIndex={row.position} selectedCheckId={refs.selectedCheckId}
          onSuggest={refs.handleSuggestAlt} onRemove={refs.canRemoveOrRestore ? refs.handleRemoveRef : undefined} onReverify={refs.handleReverify}
          onReverifyAllDatabases={refs.handleReverifyAllDatabases} onMoveReviewList={canMove ? refs.handleMoveReviewList : undefined}
          referenceLists={lists} searchOperation={refs.getReferenceSearchOperation(row.raw, row.position)}
          onCancelReferenceSearch={refs.handleCancelReferenceSearch} onEditMetadata={refs.handleEditMetadata}
          onRestoreExtractedMetadata={refs.handleRestoreExtractedMetadata} reverifyBusy={refs.isReverifying(ident)}
          reverifyAction={refs.getReverifyAction(ident)} suggestBusy={refs.isSuggesting(ident)} removeBusy={refs.isRemoving(ident)}
          moveBusy={refs.isMoving(ident)} globalBusy={!!refs.globalBusy} />
      )}
    </div>
  )
}
