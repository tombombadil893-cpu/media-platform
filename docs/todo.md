# Project to-do list

Updated 30 November 2026 from the user's feedback on v0.20.0. These are open tasks, not completed fixes.

- [ ] **High priority — Fix downloads.** The user reports that downloads do not work. Reproduce the failure on the installed server and identify whether it occurs during provider selection, strategy review, queue admission, transfer, verification or import. Surface actionable errors, fix the cause, and verify the complete download-to-playback flow. Preserve existing media, settings and recovery data. Passing simulated tests or seeing a provider's episode list does not establish that household downloads work.
- [ ] **Show everything in English.** Use English throughout the interface and displayed title/episode metadata, descriptions, status messages and errors. Prefer established English titles and clearly handle missing translations. Retain original/Russian/romaji aliases for search, and preserve the user's chosen DUB and audio languages.
- [ ] **Find and evaluate better anime providers.** Compare title coverage, reliability, multilingual lookup, episode completeness, Russian DUB options, quality and working acquisition paths. Validate availability and download behavior separately; recommend replacements or additions based on evidence, then integrate the selected providers through the existing review, policy and verification flow.

The user authorized committing and pushing the current project work after recording these tasks. Implementation of the tasks above is still outstanding.
