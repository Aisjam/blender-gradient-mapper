[← Back to Aisjam's Blender Tools](https://github.com/Aisjam/Blender)

# Gradient Mapper — v0.1.1

A Blender N-panel tool for **selection-driven gradient-atlas UV mapping**, using one image and shared material. Apply stylised lighting and material profiles to selected faces in Edit Mode, then fine-tune tones and contrast with one-click UV adjustments.

## Features

- Generate a gradient map with four colour bands by default, or load an existing one.
- Automatically detect suffixes like `Stone_128x8.png`: **128 = gradient height**, **8 = number of bands**.
- Select band index using numbered buttons directly beneath the preview. Index changes preserve existing V shading.
- Material profiles: Diffuse, Matte, Metallic, Glossy, Brushed, Toon and Solid Shaded.
- World +Z top-down lighting using **selection-relative**, **connected-island**, or **object** bounds.
- BVH raycast ambient occlusion with adjustable strength, radius and samples.
- Symmetrical left/right Tone and Contrast buttons: 10% and 1% steps.
- Full-width Flip Y and Flatten Y buttons.
- Dedicated `GradientUV` channel; only selected faces are updated.
- Save the atlas as a PNG for use in game engines.

## Install

In Blender 4.2 or newer, open **Edit → Preferences → Add-ons → Install from Disk** and select a ZIP containing the `gradient_mapper` directory. Enable **Gradient Mapper**, then in the 3D View press **N** and open the Gradient Mapper tab.

To install directly from this source repository, download it as ZIP and ensure Blender recognises the `gradient_mapper` package inside the archive.

## Workflow

1. Generate or load one gradient image.
2. Select mesh faces in Edit Mode.
3. Click a numbered colour-band button (horizontal UV index).
4. Click a material-profile button to create UVs relative to the selection's bounds.
5. Adjust Lighten/Darken or Contrast by 10% or 1%, then Flip Y or Flatten Y as needed.
6. Select other faces and repeat.

The X coordinate is determined by the band: `U = (index + 0.5) / band_count`. The vertical coordinate encodes the lighting and material response. A band selection is **not a separate texture/material**.

## Technical notes

- Tested in Blender 4.3.2. Blender 5.x GUI compatibility has not been verified.
- Metallic, glossy and brushed profiles fake reflections statically via UV deformation; they are not view-dependent PBR.
- Mesh subdivisions control the spatial resolution of UV folds and AO.
- No topology changes are made automatically.
- Existing UV maps and unselected faces are preserved.
- Sample count and scene-wide AO affect baking time.

## Project

[Website](https://aisjam.com.au/) · [GitHub](https://github.com/Aisjam) · [YouTube](https://www.youtube.com/@Aisjam) · [Aisjam 3D](https://www.youtube.com/@Aisjam3D) · [Aisjam Immersive](https://www.youtube.com/@AisjamImmersive)

If you find this tool useful, consider giving the repository a ⭐.

Created by [Aisjam](https://aisjam.com.au/).
