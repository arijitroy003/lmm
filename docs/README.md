# Documentation

- [Getting started and operating the workbench](../README.md)
- [Canonical project specifications](../specs/README.md): current contracts, gaps, source entrypoints, and tests.
- [Agent guidance](../AGENTS.md): task routing, invariants, and verification/delivery rules.
- [Statistical methods and safeguards](statistical-methods.md)
- [Architecture and workflow boundaries](architecture.md)
- [Validation and local release evidence](validation.md)
- [Local release history](release-history.md)
- [Initial repository import](repository-import.md)

Detailed behavior belongs in `specs/`. Guides here summarize it; protocol files and
dated validation/release reports retain their original provenance. Historical test
counts and deployment records do not describe the current running environment.

## Source specifications

- [Protocol 3](RG_LMM_Protocol_3.docx): current statistical requirements.
- [Figure specification](script_violin_bar_chart.docx): publication figure requirements.
- [Protocol 2](RG%20LMM%20Protocol%20%282%29.docx): retained historical specification.

The application implements its own statistical and figure helpers. The companion
scripts referenced by the source documents were not available. Where older Wald
examples conflict with Protocol 3's GLMM guidance, the implementation uses the
full-versus-null likelihood-ratio test, or requested null parametric bootstrap.
