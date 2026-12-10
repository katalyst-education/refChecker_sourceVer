# SourceVerifier buttons and result panels

## 1. Shared controls

### 1.0 Corner radius

Use the shared 8 px radius for action buttons, icon buttons, segmented tabs, and inline reference controls.

### 1.1 Size and theme

The standard action height is 28 px with 12 px horizontal padding. Dense reference actions use 22 px with 9 px horizontal padding. The tokens and focus ring live in `web-ui/src/index.css` and use the active theme.

### 1.2 Button

Use `Button` for standard actions. The `outline` variant uses the themed action fill, hover fill, and shared border. The reference chat button uses the same text, background, and border colors as **Abstract**.

### 1.3 State changes

Keep the control's size and border stable during hover, loading, and disabled states. Reserve a fixed slot when an icon may turn into a spinner.

### 1.4 IconButton

Use `IconButton` for icon-only actions such as closing the assistant. Set an accessible label and use the 28 px default or the 22 px compact size.

## 2. Paper results

The paper status card contains **Chat & Summarize** below the paper metadata and **Share results** in the same card. The assistant panel opens beneath the status controls. Sharing includes the summary and verdict and lets the user download the full reference list or selected custom lists.

Place **Re-extract errors & unverified** beside **Chat & Summarize**. Keep the latest re-extraction status and the collapsed history of earlier runs in the card footer.

Citation numbering appears in the results of the initial check. Automatic retraction screening shows an alert when it finds a retracted reference.

## 3. Assistant

### 3.1 Changing labels

Use `LabelSizer` to reserve the widest live label for controls such as **Send** and **Sending…**.

### 3.4 Panel

Keep the **Summarize** and **Chat** tab widths stable across the selected states. The assistant details use the full width of the host card. Set the chat input to border-box sizing.

## 4. Reference controls

### 4.7 Additional Info

Place **Chat about this reference** immediately after **Claim**. The chat panel opens below the controls. Put reference URLs in **Links** and match attribution under **Verification**.

## 5. Verification

The offline Playwright suite checks the paper-level assistant, sharing, automatic screening results, and the reference assistant's placement and colors. Frontend component tests cover shared button geometry, the label sizer, and the result panels.
