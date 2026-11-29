# Model quality gates (default starting targets, not universal truths)
All metrics must be computed, no fabricated scores. Use asset-specific profiles; document exceptions before export. Technical pass is necessary but not artistic approval.

| Check | Default gate |
|---|---|
| NaN/Inf, zero-area faces, zero-length edges | 0 |
| Duplicate unintended faces/vertices | 0 within scale-aware tolerance |
| Closed solid components | no unintended open/nonmanifold edges |
| Open sheets | declared boundaries permitted |
| Self-intersection | no unintended intersections; intended assembled overlaps listed |
| Normals | coherent orientation; no visible shading artifacts |
| Triangle count | <= declared budget after triangulation |
| UV | no undeclared overlap; islands within declared tile; padding at least 4px at 2K, adapt to mip needs |
| Texel density | default +/-20% within equivalent surfaces; documented exceptions |
| Deformation | test extreme expected poses, no severe collapse/tearing; normalized weights tolerance 1e-4 |
| Export | no missing texture references, no unintended transform/scale change |

For a mid-range PC default budgets (adjust to shot size and gameplay): small prop 1–5k tris, large prop 5–20k, hero mech 20–60k, stylized character 10–35k; textures 1K/2K/4K by size. LOD target ratios 1, 0.5, 0.25, 0.1 only if silhouette remains acceptable. Static hard surface may use triangles/ngons on planar surfaces if triangulation and shading pass. Deforming meshes need purposeful edge flow around joints; no universal quad percentage. Subdivision source needs appropriate support loops. Keep source modifiers where useful.

Require contact sheet: front, back, side, top, 3/4, clay, wireframe, material, UV checker; detail crops and deformation poses when relevant. Wireframe overlay must be actual mesh, no painted lines. Use same camera and scale for before/after. Measure actual exported triangle count. Report each check PASS/FAIL/NOT RUN/NOT APPLICABLE, threshold, observed value, evidence path. Separate subjective critique with explicit visible findings. Critical fail blocks export; exceptions require user approval.
