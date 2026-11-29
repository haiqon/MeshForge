# Roadmap
Execute in dependency order. Do a vertical slice after P05, adding minimal rendering/QA/export early. Each stage requires actual tests; record blockers and continue independent work.

- P00: Audit — inventory source, environment, license, ABI; acceptance: audit report with evidence.
- P01: Extension — manifest, registration, UI skeleton with functional diagnostics; acceptance: clean profile install.
- P02: MCP — protocol, auth, queue, Claude configuration; acceptance: actual Claude E2E or NOT RUN.
- P03: Registry — schemas, jobs, transactions, recovery; acceptance: rollback and cancellation tests.
- P04: Geometry — BMesh operations, stable selectors, loft/sweep; acceptance: B01 geometric tests.
- P05: Hard surface — profiles, bevel, panels, joints; acceptance: B01 render and topology.
- P06: CAD/surfaces — choose backend, tessellation; acceptance: dimension/tolerance tests.
- P07: Topology — inspect, repair, retopo adapters; acceptance: B10 defect fixtures.
- P08: Visual QA — contact sheets, reference overlays; acceptance: Claude image read test.
- P09: MeshDSL — schema, dry run, executor; acceptance: repeat recipe and rollback.
- P10: Procedural — node graph and generators; acceptance: seed repeatability.
- P11: UV — unwrap, pack, density, overlap; acceptance: checker and metrics.
- P12: Materials — PBR node library, texture generator; acceptance: material renders.
- P13: Baking — normal/AO/base/roughness etc; acceptance: bake/export checks.
- P14: Kitbash — parametric components, provenance; acceptance: component/socket tests.
- P15: Organic — templates, remesh, deform; acceptance: B05/B06 mesh evidence.
- P16: Rigging — mechanical and organic, IK, weights; acceptance: B02/B05 poses.
- P17: Environment — modules, navigation, placement; acceptance: B07/B08.
- P18: Export — LOD, collision, formats, profiles; acceptance: round-trip, engine smoke.
- P19: Autonomy — brief-to-export workflow; acceptance: B04 via Claude.
- P20: Skills — installable skills and automatic quality use; acceptance: fresh session test.
- P21: Benchmarks — B01–B10; acceptance: evidence per benchmark.
- P22: Stability — security, failure, performance, recovery; acceptance: negative tests.
- P23: Release — single ZIP, licenses, docs; acceptance: clean profile install/uninstall.
