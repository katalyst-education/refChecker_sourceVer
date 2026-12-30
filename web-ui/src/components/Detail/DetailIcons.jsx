// Path data copied from @carbon/icons artboards (16px variants where Carbon ships one) (Apache-2.0, IBM Corp.); inline like Shell/ShellIcons.jsx.
function svg(children, { size = 16, viewBox = '0 0 32 32', ...rest }) {
  return (
    <svg xmlns='http://www.w3.org/2000/svg' viewBox={viewBox} width={size} height={size} fill='currentColor' focusable='false' aria-hidden='true' {...rest}>
      {children}
    </svg>
  )
}

export const ArrowLeftIcon = (props) => svg(<><path d="M6.7 12.3 2.9 8.5 15 8.5 15 7.5 2.9 7.5 6.7 3.7 6 3 1 8 6 13z" /></>, { viewBox: '0 0 16 16', ...props })
export const RenewIcon = (props) => svg(<><path d="M12,10H6.78A11,11,0,0,1,27,16h2A13,13,0,0,0,6,7.68V4H4v8h8Z" /><path d="M20,22h5.22A11,11,0,0,1,5,16H3a13,13,0,0,0,23,8.32V28h2V20H20Z" /></>, props)
export const ShareIcon = (props) => svg(<><path d="M23,20a5,5,0,0,0-3.89,1.89L11.8,17.32a4.46,4.46,0,0,0,0-2.64l7.31-4.57A5,5,0,1,0,18,7a4.79,4.79,0,0,0,.2,1.32l-7.31,4.57a5,5,0,1,0,0,6.22l7.31,4.57A4.79,4.79,0,0,0,18,25a5,5,0,1,0,5-5ZM23,4a3,3,0,1,1-3,3A3,3,0,0,1,23,4ZM7,19a3,3,0,1,1,3-3A3,3,0,0,1,7,19Zm16,9a3,3,0,1,1,3-3A3,3,0,0,1,23,28Z" /></>, props)
export const EditIcon = (props) => svg(<><path d="M2 26H30V28H2z" /><path d="M25.4,9c0.8-0.8,0.8-2,0-2.8c0,0,0,0,0,0l-3.6-3.6c-0.8-0.8-2-0.8-2.8,0c0,0,0,0,0,0l-15,15V24h6.4L25.4,9z M20.4,4L24,7.6 l-3,3L17.4,7L20.4,4z M6,22v-3.6l10-10l3.6,3.6l-10,10H6z" /></>, props)
export const TrashCanIcon = (props) => svg(<><path d="M12 12H14V24H12z" /><path d="M18 12H20V24H18z" /><path d="M4,6V8H6V28a2,2,0,0,0,2,2H24a2,2,0,0,0,2-2V8h2V6ZM8,28V8H24V28Z" /><path d="M12 2H20V4H12z" /></>, props)
export const CloseIcon = (props) => svg(<><path d="M17.4141 16 24 9.4141 22.5859 8 16 14.5859 9.4143 8 8 9.4141 14.5859 16 8 22.5859 9.4143 24 16 17.4141 22.5859 24 24 22.5859 17.4141 16z" /></>, props)
export const BookmarkIcon = (props) => svg(<><path d="M24,4V26.75l-7.1-3.59-.9-.45-.9.45L8,26.75V4H24m0-2H8A2,2,0,0,0,6,4V30L16,25,26,30V4A2,2,0,0,0,24,2Z" /></>, props)
export const BookmarkFilledIcon = (props) => svg(<><path d="M24,2H8A2,2,0,0,0,6,4V30l10-5.0538L26,30V4A2,2,0,0,0,24,2Z" /></>, props)
export const WarningAltIcon = (props) => svg(<><path d="M14.5,14h-13c-0.2,0-0.3-0.1-0.4-0.2c-0.1-0.2-0.1-0.3,0-0.5l6.5-12C7.7,1,8,0.9,8.2,1.1c0.1,0,0.2,0.1,0.2,0.2l6.5,12 c0.1,0.2,0.1,0.3,0,0.5C14.9,13.9,14.7,14,14.5,14z M2.3,13h11.3L8,2.5L2.3,13z" /><path d="M7.5 6H8.5V9.5H7.5z" /><path d="M8,10.8c-0.4,0-0.8,0.3-0.8,0.8s0.3,0.8,0.8,0.8c0.4,0,0.8-0.3,0.8-0.8S8.4,10.8,8,10.8z" /></>, { viewBox: '0 0 16 16', ...props })
export const HelpIcon = (props) => svg(<><path d="M8,1C4.1,1,1,4.1,1,8s3.1,7,7,7s7-3.1,7-7S11.9,1,8,1z M8,14c-3.3,0-6-2.7-6-6s2.7-6,6-6s6,2.7,6,6S11.3,14,8,14z" /><circle cx="8" cy="11.8" r=".8" /><path d="M8.5,4H7.8C6.5,4,5.5,5,5.5,6.2c0,0,0,0,0,0v0.2h1V6.2C6.5,5.6,7.1,5,7.8,5h0.8c0.7,0,1.2,0.6,1.2,1.2S9.2,7.5,8.5,7.5h-1 v2.2h1V8.5c1.2,0,2.2-1,2.2-2.2S9.7,4,8.5,4z" /></>, { viewBox: '0 0 16 16', ...props })
export const CheckmarkIcon = (props) => svg(<><path d="M8 13.2 3.6 8.8 2.7 9.7 7.1 14.1 8 15 16.5 6.5 15.6 5.6z" /><path d="M15.6 5.6 8 13.2 3.6 8.8 2.7 9.7 7.1 14.1 8 15 16.5 6.5 15.6 5.6z" /></>, props)
export const SearchIcon = (props) => svg(<><path d="M15,14.3L10.7,10c1.9-2.3,1.6-5.8-0.7-7.7S4.2,0.7,2.3,3S0.7,8.8,3,10.7c2,1.7,5,1.7,7,0l4.3,4.3L15,14.3z M2,6.5 C2,4,4,2,6.5,2S11,4,11,6.5S9,11,6.5,11S2,9,2,6.5z" /></>, { viewBox: '0 0 16 16', ...props })
export const ChevronDownIcon = (props) => svg(<><path d="M5 6 0 1 .7.3 5 4.6 9.3.3 10 1z" /></>, { viewBox: '0 0 16 16', ...props })
export const ChevronRightIcon = (props) => svg(<><path d="M6 5 1 10 .3 9.3 4.6 5 .3.7 1 0z" /></>, { viewBox: '0 0 16 16', ...props })
export const CopyIcon = (props) => svg(<><path d="M28,10V28H10V10H28m0-2H10a2,2,0,0,0-2,2V28a2,2,0,0,0,2,2H28a2,2,0,0,0,2-2V10a2,2,0,0,0-2-2Z" /><path d="M4,18H2V4A2,2,0,0,1,4,2H18V4H4Z" /></>, props)
export const InformationFilledIcon = (props) => svg(<><path fill="none" d="M16,8a1.5,1.5,0,1,1-1.5,1.5A1.5,1.5,0,0,1,16,8Zm4,13.875H17.125v-8H13v2.25h1.875v5.75H12v2.25h8Z" data-icon-path="inner-path" /><path d="M16,2A14,14,0,1,0,30,16,14,14,0,0,0,16,2Zm0,6a1.5,1.5,0,1,1-1.5,1.5A1.5,1.5,0,0,1,16,8Zm4,16.125H12v-2.25h2.875v-5.75H13v-2.25h4.125v8H20Z" /></>, props)
export const UndoIcon = (props) => svg(<><path d="M20,10H7.8149l3.5874-3.5859L10,5,4,11,10,17l1.4023-1.4146L7.8179,12H20a6,6,0,0,1,0,12H12v2h8a8,8,0,0,0,0-16Z" /></>, props)
export const MagicWandIcon = (props) => svg(<><path d="M29.4141,24,12,6.5859a2.0476,2.0476,0,0,0-2.8281,0l-2.586,2.586a2.0021,2.0021,0,0,0,0,2.8281L23.999,29.4141a2.0024,2.0024,0,0,0,2.8281,0l2.587-2.5865a1.9993,1.9993,0,0,0,0-2.8281ZM8,10.5859,10.5859,8l5,5-2.5866,2.5869-5-5ZM25.4131,28l-11-10.999L17,14.4141l11,11Z" /><path d="M2.586 14.586H5.414V17.414H2.586z" transform="rotate(-45 4 16)" /><path d="M14.586 2.586H17.414V5.414H14.586z" transform="rotate(-45 16 4)" /><path d="M2.586 2.586H5.414V5.414H2.586z" transform="rotate(-45 4 4)" /></>, props)
export const ListIcon = (props) => svg(<><path d="M10 6H28V8H10z" /><path d="M10 24H28V26H10z" /><path d="M10 15H28V17H10z" /><path d="M4 15H6V17H4z" /><path d="M4 6H6V8H4z" /><path d="M4 24H6V26H4z" /></>, props)
export const OverflowMenuVerticalIcon = (props) => svg(<><circle cx="16" cy="8" r="2" /><circle cx="16" cy="16" r="2" /><circle cx="16" cy="24" r="2" /></>, props)
export const LaunchIcon = (props) => svg(<><path d="M13,14H3c-0.6,0-1-0.4-1-1V3c0-0.6,0.4-1,1-1h5v1H3v10h10V8h1v5C14,13.6,13.6,14,13,14z" /><path d="M10 1 10 2 13.3 2 9 6.3 9.7 7 14 2.7 14 6 15 6 15 1z" /></>, { viewBox: '0 0 16 16', ...props })
export const AddIcon = (props) => svg(<><path d="M17 15 17 8 15 8 15 15 8 15 8 17 15 17 15 24 17 24 17 17 24 17 24 15z" /></>, props)
export const DownloadIcon = (props) => svg(<><path d="M13 7 12.3 6.3 8.5 10.1 8.5 1 7.5 1 7.5 10.1 3.7 6.3 3 7 8 12z" /><path d="M13,12v2H3v-2H2v2l0,0c0,0.6,0.4,1,1,1h10c0.6,0,1-0.4,1-1l0,0v-2H13z" /></>, { viewBox: '0 0 16 16', ...props })
