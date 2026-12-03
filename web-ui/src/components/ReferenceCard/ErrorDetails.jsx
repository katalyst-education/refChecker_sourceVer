/**
 * Error/warning details display
 */
import { findingComparisonValues } from '../../utils/findingValues'

export default function ErrorDetails({ title, items, type }) {
  const colorConfig = type === 'error' 
    ? { text: 'var(--color-error)', bg: 'var(--color-error-bg)' }
    : { text: 'var(--color-warning)', bg: 'var(--color-warning-bg)' }

  return (
    <div>
      <h4 
        className="text-xs font-medium mb-1"
        style={{ color: colorConfig.text }}
      >
        {title} ({items.length})
      </h4>
      <div className="space-y-2">
        {items.map((item, i) => {
          const comparison = findingComparisonValues(item)
          return (
          <div
            key={i}
            className="p-2 rounded text-sm"
            style={{ backgroundColor: colorConfig.bg }}
          >
            <div 
              className="font-medium"
              style={{ color: 'var(--color-text-primary)' }}
            >
              {item.error_type || item.warning_type}: {item.error_details || item.warning_details}
            </div>
            {(comparison.cited || comparison.actual) && (
              <div 
                className="mt-1 text-xs space-y-1 ml-4"
                style={{ color: 'var(--color-text-secondary)' }}
              >
                {comparison.cited && (
                  <div className="flex">
                    <span className="font-medium flex-shrink-0" style={{ width: '60px' }}>cited:</span>
                    <span>{comparison.cited}</span>
                  </div>
                )}
                {comparison.actual && (
                  <div className="flex">
                    <span className="font-medium flex-shrink-0" style={{ width: '60px' }}>actual:</span>
                    <span>{comparison.actual}</span>
                  </div>
                )}
              </div>
            )}
          </div>
          )
        })}
      </div>
    </div>
  )
}
