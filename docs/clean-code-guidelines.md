# Clean code guidelines

These guidelines are binding for architecture, implementation, and refactoring work in SourceVerifier.
They apply to new and changed code, including tests; they do not authorize a repository-wide rewrite.
Read them before designing new code or restructuring existing code.

The rules are independently worded adaptations of *Clean Code* by Robert C. Martin and contributors,
chapters 2–10 and 17, for this Python, FastAPI, and React repository.
This document is an original summary, not an extract or a replacement for the book.
The example below is a newly written illustration, not a promise of an existing application API.

## Applying the rules

- Give the Path Parity requirements in [AGENTS.md](../AGENTS.md) priority over these guidelines;
  a local design improvement must not create different verification behavior between execution paths.
- Keep verification policy in `src/refchecker` and call it from bulk, CLI, and WebUI orchestration;
  three implementations of one policy are three opportunities for results to diverge.
- Restrict `run_refchecker.py`, `backend/refchecker_wrapper.py`, and bulk wrappers to surface concerns;
  input handling, transport, progress, and rendering must not acquire independent checking rules.
- Source extraction, prompts, model choices, thresholds, defaults, and retry policy from shared modules;
  copied configuration is duplicated behavior even when its values currently match.
- Make small improvements around the code being changed (Boy Scout Rule);
  bounded cleanup is easier to review than unrelated modernization.
- Preserve observable behavior during refactoring and separate intentional behavior changes;
  reviewers need to distinguish structural improvement from a changed verification contract.
- Explain justified departures in the change description or near a non-obvious constraint;
  heuristics guide design rather than reward mechanical compliance.
- Treat every numeric size recommendation below as a review heuristic, not a mandatory limit;
  correctness, cohesion, repository tooling, and readable interfaces take precedence over counting lines.

## Naming

*Basis: Clean Code, chapters 2 and 17.*

- Name values for their purpose and meaning rather than their storage type;
  `cited_authors` conveys more than a generic container name.
- Distinguish cited metadata, resolved metadata, and suggested corrections explicitly;
  evidence must not become indistinguishable from the original citation.
- Use one domain term consistently for each concept across core, API, and UI;
  verified, unverified, warning, and error must not silently acquire surface-specific meanings.
- Name actions with verbs and domain entities with nouns;
  a reader should recognize the role of extraction, lookup, and result objects without opening their bodies.
- Include units and scope where ambiguity matters, such as `timeout_seconds` or `paper_reference_count`;
  callers must not infer units or confuse one-paper counts with batch totals.
- Choose names whose differences explain actual responsibilities;
  suffixes such as `2`, `New`, or `Info` do not establish a meaningful distinction by themselves.
- Prefer pronounceable, searchable words over private abbreviations and jokes;
  maintainers need to discuss and locate the same concept reliably.
- Reserve short index names for tiny, obvious local scopes;
  values that survive across branches or functions need names that preserve their meaning.
- Replace unexplained policy literals with appropriately owned named values;
  thresholds and error categories must be discoverable without searching for raw numbers or strings.
- Keep context in the enclosing module or type rather than repeating the project name everywhere;
  redundant prefixes conceal the part of a name that distinguishes it.
- Rename misleading identifiers when their meaning changes, updating callers and tests together;
  an old name can preserve a false contract long after the implementation has changed.
- Follow Python `snake_case` and React/JavaScript conventions already used in the touched area;
  cross-language conceptual consistency does not require identical spelling conventions.
- Translate JavaBean accessor advice into idiomatic attributes, properties, and boolean names;
  Python does not need routine `get`/`set` pairs, and React data normally arrives through named props.

## Functions

*Basis: Clean Code, chapters 3 and 17.*

- Give each function one identifiable operation at one abstraction level;
  a paper-checking coordinator should describe stages rather than also decode provider payload fields.
- Extract a helper when its name introduces a useful domain concept;
  wrappers that merely restate a single expression can add navigation without adding understanding.
- Keep functions short enough to understand without retaining distant local state;
  the book's preference for a few lines and usually fewer than about 20 is a heuristic, not a quota.
- Reduce nesting with clear guards and focused helpers;
  roughly one or two nested control levels is a useful review signal, not a ban on necessary loops.
- Put high-level operations before closely related implementation helpers where practical;
  readers should be able to follow a workflow before studying its mechanics.
- Minimize independent arguments and make ambiguous Python arguments keyword-only;
  zero to two is a useful heuristic, three merits review, and more than three needs a clear reason.
- Group arguments only when they form a real concept, such as shared checking configuration;
  an arbitrary options bag hides complexity instead of reducing it.
- Keep necessary dependencies explicit even when that increases the parameter count;
  hidden globals and mutable instance fields are worse than an honest signature.
- Split unrelated actions selected by boolean or string mode arguments;
  a keyword-only flag clarifies a call but does not repair multiple responsibilities.
- Retain legitimate configuration flags when they express one coherent operation;
  do not multiply public functions solely to avoid every boolean value.
- Return transformed data rather than quietly filling a caller-owned list or dictionary;
  visible data flow makes extraction and normalization easier to test and compose.
- Make intended mutation explicit in the operation name and ownership contract;
  a function presented as a query must not reset caches or rewrite reference fields unexpectedly.
- Separate questions from state-changing actions (Command Query Separation);
  predicates should be safe to inspect without triggering hidden application work.
- Represent required stage order through returned values passed to the next stage;
  parsing output supplied to verification is clearer than undocumented initialization order.
- Consolidate repeated provider-selection logic behind a focused dispatch boundary;
  Python callables or mappings may suffice without reproducing a Java factory hierarchy.
- Use simple loops, comprehensions, and early returns when they expose intent;
  a single-exit convention must not force deeply nested Python or JavaScript.
- Keep React rendering free of network requests and unrelated state updates;
  event handlers and effects make side effects visible and keep rendering predictable.

### Example: explicit stage flow

Use named stages and returned values to expose dependencies; the callables in this illustration
are supplied by the caller, so the example does not introduce new production entry points.

```python
def check_reference_text(text, *, extract, verify):
    references = extract(text)
    return [verify(reference) for reference in references]
```

Keep transport serialization and progress delivery outside the extraction and verification functions;
this separation lets each execution path orchestrate the same operations without forking their policy.

## Comments

*Basis: Clean Code, chapters 4 and 17.*

- Improve a confusing name or extract a meaningful operation before adding an explanation;
  prose should not compensate for an avoidably opaque implementation.
- Explain decisions, constraints, and surprising consequences rather than narrating syntax;
  the valuable information is usually why a provider workaround or evidence restriction exists.
- Document public contracts with concise Python docstrings or appropriate JavaScript documentation;
  callers need input semantics, result meaning, relevant failures, and mutation guarantees.
- Avoid mandatory boilerplate documentation for every private helper or obvious attribute;
  repeated signatures train readers to ignore the comments that matter.
- Keep comments adjacent to the implementation or assumption they describe;
  a distant note about defaults is likely to outlive the actual configuration.
- Update or remove affected comments in the same change as the code;
  inaccurate guidance can cause a maintainer to preserve the wrong behavior.
- Record temporary work with a specific reason and a trackable follow-up when available;
  a bare TODO is neither an implementation plan nor permission to leave a known defect.
- Delete abandoned code instead of preserving it in comments;
  version control provides history without making readers guess which implementation is active.
- Leave authorship journals and change logs to version control and issue tracking;
  source comments should carry technical information needed to maintain the current code.
- Preserve required legal notices and refer to the relevant license concisely;
  cleanup does not override attribution obligations.
- Keep documentation readable in the source editor without decorative banners or embedded markup noise;
  Java's Javadoc conventions do not require copying HTML-heavy comment styles into Python or React.

## Formatting

*Basis: Clean Code, chapters 5 and 17.*

- Follow any formatter or linter configured for the touched area, then the surrounding language conventions;
  the book's Java layout is not a competing formatting standard.
- Keep unrelated whitespace cleanup outside focused functional changes;
  reviewable diffs make regressions and accidental behavior changes easier to spot.
- Separate distinct ideas with blank lines and keep tightly related statements together;
  vertical grouping should communicate conceptual structure.
- Define local values near their first use and keep their lifetime narrow;
  readers should not retain a declaration across unrelated processing.
- Keep related helpers near their callers unless a genuine module boundary separates responsibilities;
  scattering tiny functions into arbitrary files increases navigation cost.
- Prefer readable line lengths and split dense expressions at meaningful boundaries;
  approximately 80–120 columns is book-derived guidance, subordinate to configured tooling.
- Review growing modules for separable responsibilities rather than enforcing a file-size ceiling;
  around 200 lines, with 500 as a larger-file warning, are heuristics rather than repository limits.
- Use ordinary indentation and avoid manual column alignment or compressed multi-statement lines;
  stable formatting exposes scope and avoids churn when identifiers change.
- Declare Python instance state coherently in initialization and keep React hooks structurally consistent;
  Java's field-order rules do not map literally to either language.
- Keep JSX readable by extracting cohesive components rather than compressing markup;
  React intentionally combines markup and JavaScript, so mixed-language advice is not a ban on JSX.

## Objects vs. Data Structures

*Basis: Clean Code, chapters 6 and 17.*

- Choose a data representation or a behavior-owning object deliberately;
  different extension needs justify different designs rather than making everything a class.
- Use transparent records for data transferred between extraction, verification, persistence, and transport;
  dataclasses, validation models, and plain objects can communicate a stable schema directly.
- Put invariants and behavior behind domain operations when callers should not manipulate internals;
  a checker should not require orchestration code to edit its private execution state.
- Expose meaningful operations rather than a getter and setter for every internal field;
  mechanical accessors provide little protection against representation changes.
- Use Python properties only where controlled access adds value, not to imitate JavaBeans;
  ordinary data attributes are appropriate for intentionally transparent records.
- Keep transport models and persistence records from accumulating verification policy;
  database or HTTP schema changes should not redefine reference verdicts.
- Apply the Law of Demeter to behavior-owning collaborators;
  ask a collaborator to perform an operation instead of traversing its internal object graph.
- Allow straightforward navigation through documented nested data where it is genuinely a data contract;
  counting dots mechanically confuses schema access with leaked object internals.
- Avoid objects that expose all mutable state while also claiming to enforce invariants;
  callers can otherwise bypass the very rules the object is meant to protect.
- Keep React props and state immutable from the consumer's perspective;
  copying or deriving data preserves ownership more clearly than mutating shared result objects.
- Use named records or explicit result fields where positional values become ambiguous;
  consumers should not have to memorize which count or metadata field occupies each slot.

## Error Handling

*Basis: Clean Code, chapters 3, 7, and 17.*

- Distinguish an operational failure from a completed check with insufficient evidence;
  an unverified reference is not automatically an exception or a metadata error.
- Use exceptions for operations that cannot fulfill their contract instead of unexplained sentinel codes;
  callers should not need a success-code branch after every step.
- Preserve structured verdict and issue data for normal verification outcomes;
  exception advice does not justify replacing the shared result schema with thrown verdicts.
- Define error types around what a caller can recover from or report differently;
  vendor-specific exception hierarchies should not dictate application policy.
- Translate external failures at a shared integration boundary and retain their cause;
  Python exception chaining preserves diagnostics without exposing provider details everywhere.
- Catch specific recoverable exceptions and let programming defects remain visible;
  a broad catch must not convert a broken invariant into an apparently successful check.
- Keep recovery separate from the main algorithm when it obscures the workflow;
  narrow error-handling helpers make both normal and failure paths understandable.
- Plan resource cleanup and consistent state before implementing the successful path;
  Python context managers and `finally` blocks handle interruption as well as ordinary completion.
- Include the failed operation and safe reference or provider context in diagnostics;
  raw stack traces alone do not explain what the checker was trying to do.
- Exclude credentials and unnecessary uploaded content from diagnostics;
  useful context must not turn failure reporting into a data leak.
- Preserve shared error/warning categories, messages, and counts across bulk, CLI, and WebUI;
  transport-specific formatting is allowed, but reclassification in a wrapper breaks Result Parity.
- Reuse shared issue policy, including `src/refchecker/core/issue_policy.py`, instead of recounting locally;
  its distinctions between warnings, informational items, and errors are policy rather than presentation.
- Apply retry decisions and fallback defaults in shared services rather than per-surface copies;
  different recovery choices can change both evidence and final verdicts.
- Treat Java checked-exception recommendations as language-specific background;
  Python and JavaScript have no checked exceptions, so document and test failure contracts instead.
- Return empty collections only when an empty result is a legitimate successful outcome;
  an empty bibliography must not silently stand in for a failed extraction request.
- Use `None`, `null`, or optional fields only for explicitly meaningful absence;
  declared optional values are idiomatic, whereas undocumented absence pushes defensive checks onto everyone.
- Validate required external inputs at the boundary and avoid passing absent required collaborators inward;
  repeated null checks deep in the pipeline usually indicate an unclear contract.
- Handle rejected promises and asynchronous failures at a deliberate UI boundary;
  React presentation should report shared failures without inventing a different verification outcome.

## Boundaries

*Basis: Clean Code, chapters 8, 10, and 17.*

- Hide provider SDKs, HTTP payload quirks, and PDF extraction details behind focused adapters;
  shared checking code should depend on the operations it needs rather than each vendor's whole API.
- Define a small application-owned contract before wiring an uncertain external integration;
  a fake implementation lets development proceed without spreading guesses through production code.
- Use Python protocols, callables, or duck typing when they express that contract clearly;
  Java interface inheritance is not a requirement for substitutable implementations.
- Prefer composition and explicit dependency injection over inheritance used only for reuse;
  tests can replace source lookup or model calls without a deep class hierarchy.
- Keep mutable third-party structures local when their broad API could violate application ownership;
  wrapping every dictionary is unnecessary, but exposing a provider's writable internals is risky.
- Normalize external data once at the appropriate shared boundary;
  repeated per-path interpretation creates inconsistent evidence and error categories.
- Write focused learning and contract tests for the dependency behavior actually used;
  executable assumptions expose upgrade incompatibilities without attempting to test the entire library.
- Keep FastAPI request handling and React API access separate from verification decisions;
  framework convenience must not draw domain policy into transport code.
- Prefer explicit Python and JavaScript imports despite the book's Java wildcard-import advice;
  wildcard behavior differs across languages and obscures dependencies in this repository.
- Import constants from their owning module rather than inheriting a constants-only parent;
  language-specific scoping tricks should not disguise the source of checking policy.

## Tests

*Basis: Clean Code, chapters 9 and 17.*

- Add a focused failing test for a new behavior or reproduced defect before its implementation;
  the smallest useful failure clarifies the contract before design details accumulate.
- Implement the minimum coherent behavior that satisfies the test, then refactor with tests passing;
  short feedback cycles separate discovery from structural cleanup.
- Maintain test readability and naming with the same care as production code;
  an unreadable safety net becomes expensive to extend and easy to abandon.
- Structure tests into visible setup, action, and outcome checks;
  readers should recognize the scenario without tracing unrelated fixture machinery.
- Test one behavior per case and keep only assertions that explain that behavior;
  several related assertions are preferable to an elaborate framework built to force one assertion.
- Use domain-focused fixtures and helpers without hiding the inputs that make the case significant;
  abstraction should remove setup noise, not conceal why a reference should fail.
- Keep unit tests fast, isolated, repeatable, and automatically pass/fail;
  real provider availability, test order, and manual log inspection must not decide their result.
- Replace network calls, time, and LLM responses with controlled collaborators in unit tests;
  sampling variance is not a reason to tolerate nondeterministic policy tests.
- Keep live-provider integration checks separate and explicit about their requirements;
  credentials and external service availability should not be hidden unit-test prerequisites.
- Exercise empty input, malformed metadata, missing evidence, threshold edges, and provider failures;
  typical successful citations alone cannot establish boundary correctness.
- Add regression cases around the neighborhood of a discovered defect;
  nearby inputs often reveal the same faulty assumption in another form.
- Compare shared result data through more than one execution path when feasible;
  parity tests must check references, verdicts, counts, categories, and messages rather than just exit codes.
- Cover status precedence with an error-plus-warning case as well as verified and unverified cases;
  the displayed status must remain error first, then warning, then the evidence-based outcome.
- Use coverage reports to find unexplored branches, then assess assertion quality;
  executed lines alone do not prove that the correct result was checked.
- Keep test invocation reproducible and document required setup alongside existing test instructions;
  a hidden sequence of manual preparation makes regression checks unreliable.
- Record a specific reason and follow-up for a skipped test rather than disabling a safety net silently;
  a known failure must remain distinguishable from a passing suite.

## Classes

*Basis: Clean Code, chapters 10 and 17.*

- Give each class or module one cohesive reason to change (Single Responsibility Principle);
  source lookup, comparison policy, and output rendering should not change for the same unrelated edits.
- Describe a class's responsibility in a short sentence before expanding it;
  roughly 25 words is a heuristic for detecting vague or bundled responsibilities, not a naming test.
- Split state and methods that consistently form independent groups;
  low cohesion is a stronger signal than a large method count by itself.
- Keep public operations few and purposeful while leaving implementation helpers internal;
  smaller interfaces reduce the number of assumptions clients can depend on.
- Use Python's internal-name conventions to signal encapsulation without pretending they enforce privacy;
  tests should normally exercise behavior rather than require access to hidden fields.
- Avoid moving temporary locals into object state solely to shorten signatures;
  persistent mutable state adds lifetime and ordering constraints to otherwise simple transformations.
- Use a module-level function for stateless behavior when it is the simplest honest abstraction;
  Java's preference for instance methods does not require utility classes in Python or React.
- Depend on narrow abstractions for volatile services (Dependency Inversion Principle);
  a checker should be testable with controlled metadata and model responses.
- Extend stable contracts without spreading new type checks through clients (Open-Closed Principle);
  select strategies or adapters where actual variation warrants them, not for hypothetical future features.
- Keep base contracts independent of concrete implementations;
  provider selection belongs at composition boundaries rather than in every consumer.
- Use cohesive React components and custom hooks instead of translating every responsibility into a class;
  view composition and stateful orchestration have idiomatic function-based boundaries.
- Derive UI summaries from canonical shared results rather than maintaining competing verdict state;
  duplicated state creates the same synchronization risks as duplicated algorithms.

## Smells — quick checklist

*Basis: Clean Code, chapter 17; repository-specific review prompts.*

- Flag a checking rule copied into a CLI, bulk, or WebUI wrapper; move the decision to shared code.
- Flag defaults, prompts, retry rules, or thresholds with multiple owners; establish one shared authority.
- Flag a changed result category or count in only one surface; audit all three execution paths.
- Flag a query with hidden mutation or a required undocumented call order; expose the dependency.
- Flag long argument lists, behavior selectors, and output containers; reconsider the operation's contract.
- Flag mixed transport, evidence processing, and formatting in one function; separate abstraction levels.
- Flag repeated type-selection branches; consider a shared strategy or focused dispatch boundary.
- Flag unexplained literals, vague names, and dense predicates; make the domain decision searchable.
- Flag deep collaborator traversal and writable internals; restore ownership without wrapping plain data blindly.
- Flag classes whose method groups use unrelated state; split responsibilities when the change warrants it.
- Flag empty catches, catch-all success fallbacks, and absent required inputs; define honest failure behavior.
- Flag an empty result used to conceal a failed operation; distinguish failure from legitimate absence.
- Flag obsolete explanations, commented-out implementations, and unreachable helpers; remove misleading clutter.
- Flag skipped checks, suppressed diagnostics, and manual test preparation; preserve visible safety mechanisms.
- Flag tests dependent on real LLM sampling, network access, or execution order; isolate unit-level policy.
- Flag missing edge cases and parity assertions; test the contract rather than only the happy path.
- Flag speculative frameworks or unrelated cleanup; keep the change proportional to the demonstrated need.
