# Binary license policy

This policy applies to binaries built from this repository's recipes and
published as GitHub Release assets for BOLT tests. Read it alongside
[CONTRIBUTING.md](../CONTRIBUTING.md) and the
[LLVM Developer Policy](https://llvm.org/docs/DeveloperPolicy.html). Current
LLVM policies take precedence if this document becomes outdated. Generated
binaries and archives must not be committed to this repository or
`llvm-project`; they are distributed through this repository's releases.
Third-party binaries retain their licenses; this repository's LLVM
license does not relicense them.

## License requirements

- Every part of a distributed artifact, including bundled libraries and other
  third-party material, must be covered by one or more applicable licenses
  approved by the Open Source Initiative (OSI) or recognized as Free/Libre by
  the Free Software Foundation (FSF). The applicable terms, taken together,
  must permit LLVM to build and redistribute the complete binary artifact.
- The artifact must satisfy every applicable redistribution condition. Include
  required copyright, license, attribution, and notice material with the
  artifact. Fulfill any corresponding source or other distribution obligations
  in the manner required by the licenses before publication.
- Unclear licensing, incompatible terms, or obligations that cannot be met must
  be resolved before requesting review. The application's license does not
  automatically cover third-party code incorporated into the binary or shipped
  with it. For example, a binary could contain an application under one license
  and a statically linked library under another. Redistribution may be allowed,
  but the library's terms could require a notice or source code.

The [SPDX License List](https://spdx.org/licenses/) helps identify licenses and
shows its **OSI Approved?** and **FSF Free/Libre?** fields. A license's presence
on that list alone does not establish that it meets this policy. Check the
applicable license version and text, including any exceptions.

## Pull request evidence

In the pull request description, contributors must:

1. Identify the upstream source and each applicable license, linking to the
   license texts and explaining which parts of the artifact they cover.
2. State any conditions or restrictions on redistributing the binary, such as
   required notices, attribution, license texts, corresponding source, or
   identification of modifications. If none were identified, say so explicitly.
3. Explain how each condition will be met in the published artifact or its
   accompanying distribution, including where required files can be found.

The public source, checksum, build recipe, and review requirements in
[CONTRIBUTING.md](../CONTRIBUTING.md) also apply. Reviewers should verify the
license evidence and inspect the packaged artifact before it is published.
