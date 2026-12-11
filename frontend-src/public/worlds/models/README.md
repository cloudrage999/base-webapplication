# Hand-modelled 3D assets (.glb) for the hub-link worlds

The scenes are drawn procedurally by default. Any piece can be replaced by a model an artist made (Blender, Maya, a purchased or CC0 asset pack), with no code change:

1. Export the model as **glTF Binary (.glb)** with PBR materials and textures embedded. Do not use Draco compression (it needs a CDN, the server may be offline). Meshopt compression is supported (`gltfpack -cc`).
2. Copy the file into this folder (sub-folders are fine, e.g. `frozen/hub.glb`).
3. List it in `manifest.json`. Roles per world: `sender`, `hub`, `receiver`, `environment`. World ids: `frozen lava poison magic desert forest sea`.

```json
{
  "frozen": {
    "sender":   "frozen/sender.glb",
    "hub":      { "url": "frozen/hub.glb", "scale": 1.0, "y": 0, "rot": 0 },
    "receiver": "frozen/receiver.glb",
    "environment": { "url": "frozen/world.glb", "scale": 1, "y": -5 }
  }
}
```

Conventions
- **Stations** (`sender`, `hub`, `receiver`): the model is centred sideways and scaled so its widest horizontal radius is 1 unit; the scene then scales it (hub x8, sender/receiver x5). Author with the deck / walking surface at y = 0 and the keel below it. `scale` adjusts the size, `y` the height, `rot` the rotation (radians).
- **environment**: replaces the procedural terrain and far mountains (sky, lights, liquid and particles stay). Used at its authored size times `scale`, shifted by `y`. The station pads sit at roughly y = -4.6, so model the play area around that height or shift it with `y`.
- Status (connected / warning / down) is still shown by the captions, the link streams and the pad light, so a model does not need to animate for it.
- If a file is missing or fails to load, the procedural piece is used. An empty manifest (`{}`) changes nothing.
- Keep each file below roughly 5 MB and 150k triangles: the models are downloaded by every browser that opens the dashboard.
- Check the licence of every asset you add (CC0 / CC-BY / purchased with a redistribution right) and note it in `LICENSE.md` next to the files.
