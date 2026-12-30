import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { Theme } from '@carbon/react/es/components/Theme/index.js';
import ShellMenuButton from './ShellMenuButton';

const setup = (props = {}) =>
  render(
    <Theme theme='g10'>
      <ShellMenuButton onClick={() => {}} expanded={false} {...props} />
    </Theme>
  );

describe('ShellMenuButton', () => {
  it('has the accessible name Open menu and type button', () => {
    setup();
    const button = screen.getByRole('button', { name: 'Open menu' });
    expect(button.getAttribute('type')).toBe('button');
    expect(button.hasAttribute('aria-controls')).toBe(false);
  });

  it('reflects expanded state via aria-expanded', () => {
    const { rerender } = setup();
    expect(screen.getByRole('button', { name: 'Open menu' }).getAttribute('aria-expanded')).toBe('false');
    rerender(
      <Theme theme='g10'>
        <ShellMenuButton onClick={() => {}} expanded />
      </Theme>
    );
    expect(screen.getByRole('button', { name: 'Open menu' }).getAttribute('aria-expanded')).toBe('true');
  });

  it('calls onClick when clicked', () => {
    const onClick = vi.fn();
    setup({ onClick });
    fireEvent.click(screen.getByRole('button', { name: 'Open menu' }));
    expect(onClick).toHaveBeenCalledTimes(1);
  });
});
