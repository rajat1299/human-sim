"""python -m world.assets regenerates the committed scene assets."""
from .compile import params_document
from .ifc import export_ifc
from .kitchen import ASSETS, KitchenParams, kitchen


def generate(directory=ASSETS):
    (directory / "kitchen-adjustable.json").write_text(params_document(KitchenParams()))
    export_ifc(kitchen(), directory / "kitchen.synthetic.ifc")


if __name__ == "__main__":
    generate()
