# Milestone 7 Slice 1 evidence: independent LEAN validation

Requirement: `REQ-VALIDATION-002` (`active`, not `implemented`). Scope: synthetic, pre-holdout-only
independent validation. Verification date: 2026-08-11 America/Los_Angeles.

## Reproducible result

The golden case contains 55 sessions (`2022-01-03` through `2022-03-22`), 384 raw bars for the
seven non-conflicted instruments, the pre-holdout split/dividend facts, audit-only `bbb` conflict
evidence, and all six scheduled scans. It contains no session after `2022-03-22` and no holdout
seal, commitment, release request, or release authority.

- Case SHA-256: `4b7b3c7c9e205340bd0bbe398d2f34e23447f721d5dc03716ad4b71b5ffa3d0d`
- First evidence SHA-256: `1d40cbfe93737961f90445a7237b80fc7a4ea929e7db94b2dcc26abef69ceb8c`
- Second evidence SHA-256: `1d40cbfe93737961f90445a7237b80fc7a4ea929e7db94b2dcc26abef69ceb8c`
- Comparison: `MATCH`
- Final independently derived cohort: `aaa`, `ddd`, `eee`, `renamed`, `spy-synthetic`
- Evidence: 55 sessions, six signals, 10 orders, 10 fills, 10 fee records, 10 slippage records,
  three cash states, 10 holding states, and three portfolio-value states; ending gross exposure is
  zero.

Canonical fixtures are
`tests/fixtures/milestone7/independent-validation-case.json` and
`tests/fixtures/milestone7/independent-engine-evidence.json`. A mismatch remains evidence and makes
`--require-match` exit nonzero; there is no promotion operation.
The case digest above is enforced as the immutable approved Slice 1 transport anchor by both the
Python serialized boundary and C# executable; a self-consistent bar mutation with the old claimed
snapshot identity is rejected before scanning.

## Toolchain and artifact evidence

- `QuantConnect.Lean` is exactly `2.5.17924`; `packages.lock.json` locks the complete 87-node NuGet
  graph and every content hash. Official NuGet availability and the package were verified before
  implementation. LEAN's source license is Apache-2.0.
- Repository-root `global.json` selects .NET SDK `10.0.302` with roll-forward disabled for root,
  CI, and adapter commands. The adapter and CI also require `dotnet --version` to return that exact
  version. The official macOS arm64 archive
  SHA-512 was verified as
  `b2286dec9177e8b5543ff2fe95c84db358b87ec2a36a0d34a29033d70279940fd1134af56c4299648f8950db2d6ce35237698cf2818d9abc670c2c1664c92ac0`.
- CI pins `actions/setup-dotnet` to
  `26b0ec14cb23fa6904739307f278c14f94c95bf1`, restores in locked mode, builds Release with warnings
  as errors, and requires the two-run match within 30 minutes.
- NuGet audit mode is `all`. Patched direct overrides are `System.Drawing.Common 4.7.2`,
  `System.Net.Http.WinHttpHandler 4.5.4`, `System.ServiceModel.Primitives 4.10.3`, and
  `System.Security.Cryptography.Pkcs 10.0.13`.
- `DotNetZip 1.16.0` has no patched release for `GHSA-xhg6-9j5j-w4vf`. The one advisory is narrowly
  suppressed because this executable has no archive input or extraction path: it reads only one
  size-bounded JSON document. All other advisories remain warnings-as-errors.
- The C# harness has no Python interpreter, Python algorithm, Python.NET runtime use, or Python
  runtime/deployment requirement. Public `QuantConnect.Common` metadata exposes Python overloads,
  so the pinned graph necessarily retains `QuantConnect.pythonnet@2.0.64` as a compile-only/private
  reference. A diagnostic build without the explicit asset restriction copied `Python.Runtime.dll`
  and was rejected by `RejectPythonRuntime`; retaining the restriction is therefore necessary to
  isolate the runtime boundary. The locked MIT package is recorded below, and every release build
  fails if `Python.Runtime.dll` reaches output. The MSBuild `Run` target and outward adapter also
  scan the Release output before every no-build execution, preventing stale failed-build artifacts
  from running. The CLI accepts no caller-selected project or executable path. No Docker, LEAN CLI,
  QuantConnect account, hosted service, provider, broker connection, credential, or secret is used.

## Complete dependency and redistribution audit

Every node in `packages.lock.json` is accounted for below. Repository/package license files and
NuGet license expressions establish project use and redistribution permission. Binary
redistribution must preserve the applicable license/notice texts. LGPL libraries remain
dynamically linked and unmodified; source/relinking terms must be honored by any later distributor.

- Apache-2.0: `CloneExtensions@1.3.0`, `fasterflect@3.0.0`,
  `Giraffe.ViewEngine.StrongName@2.0.0-alpha1`, `McMaster.Extensions.CommandLineUtils@2.6.0`,
  `Microsoft.AspNetCore.Html.Abstractions@2.2.0`, `Microsoft.Extensions.ObjectPool@5.0.10`,
  `NodaTime@3.0.5`, `protobuf-net@3.1.33`, `protobuf-net.Core@3.1.33`,
  `RestSharp@106.12.0`, and all `QuantConnect.*@2.5.17924` packages except the separately listed
  Python.NET package: `Algorithm`, `Algorithm.CSharp`, `Algorithm.Framework`, `AlgorithmFactory`,
  `Api`, `Brokerages`, `Common`, `Compression`, `Configuration`,
  `DownloaderDataProvider.Launcher`, `Indicators`, `Lean`, `Lean.Engine`, `Logging`, `Messaging`,
  `Optimizer`, `Optimizer.Launcher`, `Queues`, `Research`, and `ToolBox`.
- MIT: `DynamicInterop@0.9.1`, `DynamicObj@2.0.0`, `FSharp.Core@8.0.400`,
  `Humanizer.Core@2.14.1`, `MathNet.Numerics@5.0.0`, `Microsoft.Bcl.AsyncInterfaces@8.0.0`,
  `Microsoft.Bcl.HashCode@1.1.1`, `Microsoft.CodeAnalysis@4.8.0`,
  `Microsoft.CodeAnalysis.Analyzers@3.3.4`, `Microsoft.CodeAnalysis.Common@4.8.0`,
  `Microsoft.CodeAnalysis.CSharp@4.8.0`, `Microsoft.CodeAnalysis.CSharp.Workspaces@4.8.0`,
  `Microsoft.CodeAnalysis.VisualBasic@4.8.0`,
  `Microsoft.CodeAnalysis.VisualBasic.Workspaces@4.8.0`,
  `Microsoft.CodeAnalysis.Workspaces.Common@4.8.0`, `Microsoft.DotNet.Interactive@1.0.0-beta.24229.4`,
  `Microsoft.DotNet.Interactive.Documents@1.0.0-beta.24229.4`,
  `Microsoft.DotNet.Interactive.Formatting@1.0.0-beta.24229.4`,
  `Microsoft.IO.RecyclableMemoryStream@3.0.1`, `Microsoft.NETCore.Platforms@3.1.4`,
  `Microsoft.Win32.SystemEvents@4.7.0`, `Newtonsoft.Json@13.0.2`, `Plotly.NET@5.1.0`,
  `Plotly.NET.CSharp@0.13.0`, `Plotly.NET.Interactive@5.0.0`,
  `QuantConnect.pythonnet@2.0.64`, `SharpZipLib@1.3.3`,
  `System.CommandLine@2.0.0-beta4.22272.1`,
  `System.CommandLine.NamingConventionBinder@2.0.0-beta4.22272.1`,
  `System.ComponentModel.Annotations@4.7.0`, `System.ComponentModel.Composition@6.0.0`,
  `System.Composition@7.0.0`, `System.Composition.AttributedModel@7.0.0`,
  `System.Composition.Convention@7.0.0`, `System.Composition.Hosting@7.0.0`,
  `System.Composition.Runtime@7.0.0`, `System.Composition.TypedParts@7.0.0`,
  `System.Drawing.Common@4.7.2`, `System.Net.Http.WinHttpHandler@4.5.4`,
  `System.Private.ServiceModel@4.10.3`, `System.Reactive@6.0.0`,
  `System.Security.Cryptography.Pkcs@10.0.13`, `System.Security.Cryptography.Xml@6.0.1`,
  `System.Security.Permissions@4.7.0`, `System.ServiceModel.Primitives@4.10.3`, and
  `System.Windows.Extensions@4.7.0`.
- LGPL-2.1: `Accord@3.6.0`, `Accord.Fuzzy@3.6.0`, `Accord.MachineLearning@3.6.0`,
  `Accord.Math@3.6.0`, and `Accord.Statistics@3.6.0`.
- LGPL-3.0: `NetMQ@4.0.1.6`.
- MPL-2.0: `AsyncIO@0.1.69` and `NaCl.Net@0.1.13`.
- BSD-3-Clause: `QLNet@1.13.1`.
- Microsoft Public License plus bundled BSD/Apache/zlib terms: `DotNetZip@1.16.0`.
- Dual MS-PL OR Apache-2.0: `CsvHelper@19.0.0` (the project relies on Apache-2.0).

This audit found adequate project-use and redistribution evidence for every locked node. It does
not authorize distributing a future binary without its required third-party notices, and it does
not expand this slice to any unused package capability.
