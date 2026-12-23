// Standalone spike entry, loaded only by /carbon-spike.html.
//
// CSS IMPORT ORDER MATTERS. The spike SCSS is imported first because it carries
// the `@layer theme, base, carbon, components, utilities;` statement. Cascade
// layer order is fixed by first appearance, so that statement has to reach the
// document before Tailwind's own `@layer theme, base, components, utilities;`
// from index.css. If the two imports are swapped, `carbon` is appended after
// `utilities` and Carbon starts beating Tailwind utilities.
import './carbon-spike.scss';
import './spike-tailwind.css';

import { StrictMode, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import Button from '@carbon/react/es/components/Button/index.js';
import Modal from '@carbon/react/es/components/Modal/index.js';
import { Tab, TabList, TabPanel, TabPanels, Tabs } from '@carbon/react/es/components/Tabs/Tabs.js';
import TextInput from '@carbon/react/es/components/TextInput/index.js';
import { Theme } from '@carbon/react/es/components/Theme/index.js';
import Toggle from '@carbon/react/es/components/Toggle/Toggle.js';

const BUTTON_KINDS = ['primary', 'secondary', 'tertiary', 'ghost', 'danger'];

const TAB_ITEMS = [
  { label: 'Overview', body: 'Overview panel. Arrow keys only move focus between tabs.' },
  { label: 'Details', body: 'Details panel. Press Enter or Space on a focused tab to select it.' },
  { label: 'History', body: 'History panel. Home and End jump to the first and last tab.' },
];

function CarbonSpike() {
  const [theme, setTheme] = useState('g10');
  const [clickCount, setClickCount] = useState(0);
  const [lastKind, setLastKind] = useState('none');
  const [selectedTab, setSelectedTab] = useState(0);
  const [modalOpen, setModalOpen] = useState(false);
  const [modalResult, setModalResult] = useState('not opened yet');
  const [note, setNote] = useState('');

  // Carbon's Modal returns focus to this element after it closes.
  const launcherRef = useRef(null);

  const handleButtonClick = (kind) => {
    setClickCount((count) => count + 1);
    setLastKind(kind);
  };

  const closeModal = (result) => {
    setModalOpen(false);
    setModalResult(result);
  };

  return (
    // <Theme> adds the cds--g10 / cds--g100 zone class, which re-declares the
    // Carbon tokens for everything inside it, including the inline Modal.
    <Theme theme={theme} className='carbon-spike' data-carbon-theme={theme} data-testid='spike-root'>
      <header className='mx-auto flex max-w-6xl flex-col gap-4 p-4 sm:flex-row sm:items-end sm:justify-between md:p-8'>
        <div>
          <h1 className='text-2xl font-semibold'>Carbon + Tailwind 4 spike</h1>
          <p className='mt-1 text-sm'>
            Active theme: <strong data-testid='theme-name'>{theme}</strong>
          </p>
        </div>
        <Toggle
          id='spike-theme-toggle'
          labelText='Colour theme'
          labelA='g10 (light)'
          labelB='g100 (dark)'
          toggled={theme === 'g100'}
          onToggle={(checked) => setTheme(checked ? 'g100' : 'g10')}
        />
      </header>

      {/* Tailwind responsive grid: 1 column on small screens, 2 from md up. */}
      <main
        className='mx-auto grid max-w-6xl grid-cols-1 gap-4 px-4 pb-8 md:grid-cols-2 md:gap-6 md:px-8'
        data-testid='spike-grid'
      >
        <section className='carbon-spike__panel' aria-labelledby='spike-buttons-heading'>
          <h2 id='spike-buttons-heading' className='mb-4 text-lg font-semibold'>
            Buttons
          </h2>
          <div className='flex flex-wrap gap-2' role='group' aria-label='Button kinds'>
            {BUTTON_KINDS.map((kind) => (
              <Button
                key={kind}
                kind={kind}
                data-testid={`button-${kind}`}
                className={kind === 'tertiary' ? 'pl-8' : undefined}
                onClick={() => handleButtonClick(kind)}
              >
                {kind}
              </Button>
            ))}
            <Button kind='primary' disabled data-testid='button-disabled'>
              disabled
            </Button>
          </div>
          <p className='mt-4 text-sm' role='status' data-testid='button-status'>
            Clicks: {clickCount}. Last kind: {lastKind}.
          </p>
        </section>

        <section className='carbon-spike__panel' aria-labelledby='spike-modal-heading'>
          <h2 id='spike-modal-heading' className='mb-4 text-lg font-semibold'>
            Modal
          </h2>
          <Button ref={launcherRef} data-testid='modal-launcher' onClick={() => setModalOpen(true)}>
            Open modal
          </Button>
          <p className='mt-4 text-sm' role='status' data-testid='modal-status'>
            Modal result: {modalResult}.
          </p>
        </section>

        <section className='carbon-spike__panel md:col-span-2' aria-labelledby='spike-tabs-heading'>
          <h2 id='spike-tabs-heading' className='mb-4 text-lg font-semibold'>
            Tabs (manual activation)
          </h2>
          <Tabs
            selectedIndex={selectedTab}
            onChange={({ selectedIndex }) => setSelectedTab(selectedIndex)}
          >
            {/* activation='manual': arrows move focus, Enter/Space selects. */}
            <TabList aria-label='Spike sections' activation='manual'>
              {TAB_ITEMS.map((item) => (
                <Tab key={item.label}>{item.label}</Tab>
              ))}
            </TabList>
            <TabPanels>
              {TAB_ITEMS.map((item) => (
                <TabPanel key={item.label}>{item.body}</TabPanel>
              ))}
            </TabPanels>
          </Tabs>
          <p className='mt-4 text-sm' role='status' data-testid='tab-status'>
            Selected tab: {TAB_ITEMS[selectedTab].label}.
          </p>
        </section>
      </main>

      {/* Escape, the close button and Cancel all go through
          onRequestClose. launcherButtonRef restores focus to the launcher. */}
      <Modal
        open={modalOpen}
        launcherButtonRef={launcherRef}
        modalLabel='Carbon spike'
        modalHeading='Confirm the spike'
        closeButtonLabel='Close dialog'
        primaryButtonText='Confirm'
        secondaryButtonText='Cancel'
        onRequestClose={() => closeModal('dismissed')}
        onRequestSubmit={() => closeModal('confirmed')}
      >
        <p className='mb-4'>Press Escape to dismiss. Focus returns to the Open modal button.</p>
        <TextInput
          id='spike-modal-note'
          data-modal-primary-focus
          labelText='Note (optional)'
          placeholder='Type a note'
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </Modal>
    </Theme>
  );
}

createRoot(document.getElementById('carbon-spike-root')).render(
  <StrictMode>
    <CarbonSpike />
  </StrictMode>,
);
