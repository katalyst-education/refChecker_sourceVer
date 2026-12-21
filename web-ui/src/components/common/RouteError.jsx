import RecentChecksLink from './RecentChecksLink'

export default function RouteError({ check = false, status, denied = false, onBack }) {
  let title = denied ? 'Access denied' : 'Page not found'
  let reason = denied ? 'Your account does not have permission to open this page.' : 'This address does not match a SourceVerifier page.'
  if (check) {
    title = status === 404 ? 'Check not found' : 'This check could not be opened.'
    reason = {
      404: 'This check does not exist or may have been deleted. It may also be unavailable to your account.',
      403: 'Your account does not have permission to open this check.',
      401: 'Sign in to open this check.',
    }[status] ?? 'Something went wrong while loading this check. Try again later.'
  }

  return (
    <section className="mx-auto w-full max-w-4xl p-4">
      <h2 className="text-xl font-semibold">{title}</h2>
      <p className="my-2" role="alert">{reason}</p>
      <RecentChecksLink onBack={onBack} />
    </section>
  )
}
