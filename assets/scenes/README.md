# Scene assets

| file | what it is |
|---|---|
| `kitchen-adjustable.json` | parameters of `registry://kitchen/adjustable`. Design assumptions, not measurements. |
| `kitchen.synthetic.ifc` | the same kitchen exported by `world.ifc.export_ifc`. Synthetic: not an export from a design tool. |
| `devices/powered-chair.fixture.json` | an invented device envelope for tests. Not a measured product. |

Regenerate the first two with `python -m world.assets`.

Parametric scenes with no file: `registry://workstation/desk`, `registry://workstation/loading`
and `registry://aisle/shared` (both of the last two carry an object to hand over).
