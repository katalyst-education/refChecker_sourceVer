import { StatusIcon } from '../StatusTag'
import { bannerFor } from '../detailModel'

/** Status banner (§7, §8): icon 15 + SemiBold sentence + regular sentence. */
export default function CardBanner({ row }) {
  const { strong, text } = bannerFor(row)
  return (
    <div className={'sv-banner sv-banner--' + row.status}>
      <StatusIcon status={row.status} size={15} className="sv-banner__icon" />
      <p><strong>{strong}</strong>{text}</p>
    </div>
  )
}
