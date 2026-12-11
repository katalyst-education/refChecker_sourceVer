// The pinned Carbon barrel loads the entire library during the app build.
import Button from '@carbon/react/es/components/Button/index.js';
import './ShellMenuButton.scss';

// Inline equivalent of Carbon's 16px Menu icon; avoids a direct @carbon/icons-react dependency.
function MenuIcon(props) {
  return (
    <svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' width='16' height='16' fill='currentColor' focusable='false' aria-hidden='true' {...props}>
      <path d='M2 12h12v1H2zM2 9h12v1H2zM2 6h12v1H2zM2 3h12v1H2z' />
    </svg>
  );
}

export default function ShellMenuButton({ onClick, expanded = false }) {
  return (
    <span className='inline-flex lg:hidden'>
      <Button
        type='button'
        kind='ghost'
        size='sm'
        renderIcon={MenuIcon}
        iconDescription='Open menu'
        className='sv-shell-menu-button'
        aria-label='Open menu'
        aria-expanded={Boolean(expanded)}
        onClick={onClick}
      />
    </span>
  );
}
