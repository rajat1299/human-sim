import numpy as np
import pytest

from world import compile_scene, meshes, nearest, validate
from world import geometry as g
from world.kitchen import ASSETS

ifcopenshell = pytest.importorskip("ifcopenshell")
from world.ifc import export_ifc, load_ifc  # noqa: E402


def assert_same_geometry(a, b):
    am, bm = meshes(a), meshes(b)
    assert am.keys() == bm.keys()
    for node in am:
        x, y = (np.unique(np.round(m[node][0], 4) + 0.0, axis=0) for m in (am, bm))
        assert x.shape == y.shape and np.allclose(x, y, rtol=0, atol=2e-4), node
        assert len(am[node][1]) == len(bm[node][1]), node


@pytest.mark.parametrize("units", ["m", "mm"])
def test_kitchen_round_trip(tmp_path, units):
    kitchen = compile_scene("registry://kitchen/adjustable")
    export_ifc(kitchen, tmp_path / "k.ifc", units)
    back = load_ifc(tmp_path / "k.ifc")
    assert_same_geometry(kitchen, back)
    assert {n.id: (n.parent, n.roles, n.dependencies, n.parameters) for n in back.scene.nodes} == {
        n.id: (n.parent, n.roles, n.dependencies, n.parameters) for n in kitchen.scene.nodes}
    assert {j.id: j for j in back.scene.joints} == {j.id: j for j in kitchen.scene.joints}
    assert back.sites == kitchen.sites and back.parameter_specs == kitchen.parameter_specs
    assert not back.missing_elements and back.meta["cup"]["global_id"]
    checks = {c.name: c.status for c in validate(back)}
    assert checks.pop("missing_facts") == "unknown"
    assert set(checks.values()) == {"pass"}, validate(back)


def test_committed_ifc_asset_is_current():
    assert_same_geometry(compile_scene("registry://kitchen/adjustable"),
                         load_ifc(ASSETS / "kitchen.synthetic.ifc"))


class Model:
    """Small hand-authored IFC files that do not come from our exporter."""

    def __init__(self, prefix=None, schema="IFC4"):
        self.f = ifcopenshell.file(schema=schema)
        unit = self.f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE",
                                    **({"Prefix": prefix} if prefix else {}))
        self.context = self.f.create_entity(
            "IfcGeometricRepresentationContext", ContextType="Model", CoordinateSpaceDimension=3,
            Precision=1e-6, WorldCoordinateSystem=self.axes((0, 0, 0)))
        self.f.create_entity(
            "IfcProject", GlobalId=ifcopenshell.guid.new(),
            UnitsInContext=self.f.create_entity("IfcUnitAssignment", Units=[unit]),
            RepresentationContexts=[self.context])

    def point(self, xyz):
        return self.f.create_entity("IfcCartesianPoint", tuple(float(v) for v in xyz))

    def axes(self, location, x=None):
        extra = {}
        if x is not None:
            extra = {"Axis": self.f.create_entity("IfcDirection", (0.0, 0.0, 1.0)),
                     "RefDirection": self.f.create_entity("IfcDirection",
                                                          tuple(float(v) for v in x))}
        return self.f.create_entity("IfcAxis2Placement3D", Location=self.point(location), **extra)

    def place(self, location, parent=None, x=None):
        return self.f.create_entity("IfcLocalPlacement", PlacementRelTo=parent,
                                    RelativePlacement=self.axes(location, x))

    def box(self, size):
        """Extruded rectangle with its corner at the local origin."""
        w, d, h = (float(v) for v in size)
        profile = self.f.create_entity(
            "IfcRectangleProfileDef", ProfileType="AREA", XDim=w, YDim=d,
            Position=self.f.create_entity(
                "IfcAxis2Placement2D", Location=self.point((w / 2, d / 2))))
        return self.f.create_entity(
            "IfcExtrudedAreaSolid", SweptArea=profile, Position=self.axes((0, 0, 0)),
            ExtrudedDirection=self.f.create_entity("IfcDirection", (0.0, 0.0, 1.0)), Depth=h)

    def shape(self, item, kind="SweptSolid"):
        representation = self.f.create_entity(
            "IfcShapeRepresentation", ContextOfItems=self.context,
            RepresentationIdentifier="Body", RepresentationType=kind, Items=[item])
        return self.f.create_entity("IfcProductDefinitionShape", Representations=[representation])

    def element(self, kind, name, placement, representation=None, **extra):
        return self.f.create_entity(kind, GlobalId=ifcopenshell.guid.new(), Name=name,
                                    ObjectPlacement=placement, Representation=representation,
                                    **extra)

    def save(self, path):
        self.f.write(str(path))
        return path


def test_nested_rotated_placement_is_applied_once(tmp_path):
    m = Model("MILLI")
    outer = m.place((1000, 2000, 0), x=(0, 1, 0))  # quarter turn about IFC z
    wall = m.element("IfcWall", "outer", outer, m.shape(m.box((100, 100, 100))))
    inner = m.element("IfcFurniture", "shelf", m.place((500, 0, 900), outer),
                      m.shape(m.box((400, 200, 20))))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    v = meshes(scene)[inner.GlobalId][0]
    # IFC world: x 0.8..1.0, y 2.5..2.9, z 0.9..0.92 -> canonical (x, z, -y)
    assert v.min(0) == pytest.approx((0.8, 0.9, -2.9))
    assert v.max(0) == pytest.approx((1.0, 0.92, -2.5))
    assert scene.node(inner.GlobalId).parent == wall.GlobalId
    assert scene.node(inner.GlobalId).roles == ("shelf", "support")
    assert scene.evidence[scene.node(inner.GlobalId).provenance].confidence == 0.5


def test_mapped_instances_and_missing_solids_are_reconciled(tmp_path):
    m = Model()
    source = m.f.create_entity(
        "IfcShapeRepresentation", ContextOfItems=m.context, RepresentationIdentifier="Body",
        RepresentationType="SweptSolid", Items=[m.box((0.1, 0.1, 0.1))])
    mapping = m.f.create_entity("IfcRepresentationMap", MappingOrigin=m.axes((0, 0, 0)),
                                MappedRepresentation=source)

    def instance(x):
        item = m.f.create_entity(
            "IfcMappedItem", MappingSource=mapping,
            MappingTarget=m.f.create_entity("IfcCartesianTransformationOperator3D",
                                            LocalOrigin=m.point((0, 0, 0))))
        return m.element("IfcFurniture", "cup", m.place((x, 0, 0)),
                         m.shape(item, "MappedRepresentation"))

    first, second = instance(0), instance(2)
    bare = m.element("IfcFurniture", "ghost", m.place((0, 0, 0)))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    out = meshes(scene)
    assert out[first.GlobalId][0].min(0)[0] == pytest.approx(0)
    assert out[second.GlobalId][0].min(0)[0] == pytest.approx(2)
    assert scene.missing_elements == (bare.GlobalId,)
    assert {c.name: c.status for c in validate(scene)}["intersecting_solids"] != "pass"
    assert set(scene.expected_elements) == {first.GlobalId, second.GlobalId, bare.GlobalId}
    assert any(u.node == bare.GlobalId and u.fact == "geometry" for u in scene.unresolved)
    assert {u.fact for u in scene.unresolved if u.node == first.GlobalId} == {"mass_kg", "friction"}


def test_georeference_and_large_coordinates_keep_an_inverse(tmp_path):
    m = Model()
    far = (500000.0, 2800000.0, 12.0)
    slab = m.element("IfcSlab", "floor", m.place(far), m.shape(m.box((2, 2, 0.1))))
    crs = m.f.create_entity("IfcProjectedCRS", Name="EPSG:32640")
    m.f.create_entity("IfcMapConversion", SourceCRS=m.context, TargetCRS=crs, Eastings=1000.0,
                      Northings=2000.0, OrthogonalHeight=0.0)
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    v = meshes(scene)[slab.GlobalId][0]
    assert np.abs(v).max() < 10
    assert scene.georeference["Eastings"] == "1000.0"
    from world.frames import apply, from_transform
    source = apply(from_transform(scene.scene.inverse), v) / scene.scene.scale
    assert source.min(0) == pytest.approx(far)


def door_model(tmp_path, operation):
    m = Model()
    wall_placement = m.place((0, 0, 0))
    m.element("IfcWall", "wall", wall_placement, m.shape(m.box((0.1, 0.1, 2))))
    extra = {"OperationType": operation} if operation else {}
    door = m.element("IfcDoor", "leaf", m.place((0.1, 0, 0), wall_placement),
                     m.shape(m.box((0.8, 0.04, 2))), **extra)
    return m.save(tmp_path / "d.ifc"), door.GlobalId


def test_unknown_hinge_side_is_a_bounded_scenario_until_overridden(tmp_path):
    path, door = door_model(tmp_path, None)
    scene = load_ifc(path)
    assert not scene.scene.joints
    assert {c.name: c.status for c in validate(scene)}[f"sweep:{door}"] == "unknown"
    fact, = [u for u in scene.unresolved if u.fact == "hinge_side"]
    assert fact.choices == ("left", "right")
    fixed = load_ifc(path, {f"{door}.hinge_side": "right"})
    joint, = fixed.scene.joints
    assert joint.child == door and joint.friction is None
    with pytest.raises(KeyError):
        load_ifc(path, {"nobody.hinge_side": "left"})


@pytest.mark.parametrize("operation", ["SINGLE_SWING_LEFT", "SINGLE_SWING_RIGHT"])
def test_door_swing_follows_the_ifc_operation_type(tmp_path, operation):
    path, door = door_model(tmp_path, operation)
    scene = load_ifc(path)
    joint, = scene.scene.joints
    closed = meshes(scene)[door][0]
    opened = meshes(scene, {joint.id: np.pi / 2})[door][0]
    # IFC +y is the swing side: canonical -z, hinged on that face
    assert opened[:, 2].min() == pytest.approx(closed[:, 2].min() - 0.8, abs=1e-3)
    hinge_x = closed[:, 0].min() if operation.endswith("LEFT") else closed[:, 0].max()
    assert opened[:, 0].mean() == pytest.approx(hinge_x, abs=0.03)


def test_bindings_rename_foreign_elements(tmp_path):
    path, door = door_model(tmp_path, "SINGLE_SWING_LEFT")
    scene = load_ifc(path, {"bindings": {"door": door}})
    assert scene.node("door").roles == ("door", "panel", "openable")
    with pytest.raises(ValueError):
        load_ifc(path, {"bindings": {"door": "missing"}})


def test_cupboard_is_not_a_cup(tmp_path):
    m = Model()
    item = m.element("IfcFurniture", "Wall cupboard", m.place((0, 0, 0)),
                     m.shape(m.box((1, 1, 1))))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert scene.node(item.GlobalId).roles == ("cabinet", "storage")


def test_door_with_a_frame_is_left_unresolved(tmp_path):
    m = Model()
    wall = m.place((0, 0, 0))
    m.element("IfcWall", "wall", wall, m.shape(m.box((0.1, 0.1, 2))))
    items = [m.box((0.8, 0.04, 2)), m.box((0.05, 0.04, 2))]
    items[1].Position = m.axes((0.9, 0, 0))
    representation = m.f.create_entity(
        "IfcShapeRepresentation", ContextOfItems=m.context, RepresentationIdentifier="Body",
        RepresentationType="SweptSolid", Items=items)
    door = m.element("IfcDoor", "leaf", m.place((0.1, 0, 0), wall),
                     m.f.create_entity("IfcProductDefinitionShape",
                                       Representations=[representation]),
                     OperationType="SINGLE_SWING_LEFT")
    scene = load_ifc(m.save(tmp_path / "d.ifc"))
    assert not scene.scene.joints
    assert any(u.node == door.GlobalId and u.fact == "hinge_leaf" for u in scene.unresolved)


def test_partial_solids_proxies_and_assemblies_are_reconciled(tmp_path):
    m = Model()
    representation = m.f.create_entity(
        "IfcShapeRepresentation", ContextOfItems=m.context, RepresentationIdentifier="Body",
        RepresentationType="SweptSolid", Items=[m.box((0.1, 0.1, 0.1)), m.box((0.1, 0.1, 0.0))])
    partial = m.element("IfcFurniture", "partial", m.place((0, 0, 0)),
                        m.f.create_entity("IfcProductDefinitionShape",
                                          Representations=[representation]))
    proxy = m.element("IfcProxy", "thing", m.place((1, 0, 0)), m.shape(m.box((0.1, 0.1, 0.1))),
                      ProxyType="NOTDEFINED")
    part = m.element("IfcFurniture", "part", m.place((2, 0, 0)), m.shape(m.box((0.1, 0.1, 0.1))))
    whole = m.element("IfcElementAssembly", "whole", m.place((2, 0, 0)))
    m.f.create_entity("IfcRelAggregates", GlobalId=ifcopenshell.guid.new(), RelatingObject=whole,
                      RelatedObjects=[part])
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert proxy.GlobalId in scene.expected_elements and proxy.GlobalId in meshes(scene)
    assert whole.GlobalId not in scene.missing_elements
    assert partial.GlobalId in scene.missing_elements


def test_partial_conversion_inside_a_mapped_item_is_reported(tmp_path):
    m = Model()
    source = m.f.create_entity(
        "IfcShapeRepresentation", ContextOfItems=m.context, RepresentationIdentifier="Body",
        RepresentationType="SweptSolid", Items=[m.box((0.1, 0.1, 0.1)), m.box((0.1, 0.1, 0.0))])
    mapping = m.f.create_entity("IfcRepresentationMap", MappingOrigin=m.axes((0, 0, 0)),
                                MappedRepresentation=source)
    item = m.f.create_entity(
        "IfcMappedItem", MappingSource=mapping,
        MappingTarget=m.f.create_entity("IfcCartesianTransformationOperator3D",
                                        LocalOrigin=m.point((0, 0, 0))))
    element = m.element("IfcFurniture", "typed", m.place((0, 0, 0)),
                        m.shape(item, "MappedRepresentation"))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert element.GlobalId in scene.missing_elements


def body(m, items, identifier="Body"):
    return m.f.create_entity(
        "IfcShapeRepresentation", ContextOfItems=m.context, RepresentationIdentifier=identifier,
        RepresentationType="SweptSolid", Items=items)


def with_representations(m, name, *representations):
    return m.element("IfcFurniture", name, m.place((0, 0, 0)), m.f.create_entity(
        "IfcProductDefinitionShape", Representations=list(representations)))


def test_every_body_representation_is_kept(tmp_path):
    m = Model()
    far = m.box((0.1, 0.1, 0.1))
    far.Position = m.axes((2, 0, 0))
    element = with_representations(m, "pair", body(m, [m.box((0.1, 0.1, 0.1))]), body(m, [far]))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    v = meshes(scene)[element.GlobalId][0]
    assert v[:, 0].min() == pytest.approx(0) and v[:, 0].max() == pytest.approx(2.1)
    assert not scene.missing_elements


@pytest.mark.parametrize("case", ["union", "Facetation", "Body-FallBack", ""])
def test_a_solid_that_does_not_convert_is_reported(tmp_path, case):
    m = Model()
    good, bad = m.box((0.1, 0.1, 0.1)), m.box((0.1, 0.1, 0.0))
    if case == "union":
        items, identifier = [m.f.create_entity("IfcBooleanResult", Operator="UNION",
                                               FirstOperand=good, SecondOperand=bad)], "Body"
    else:
        items, identifier = [good, bad], case
    element = with_representations(m, "part", body(m, items, identifier))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert element.GlobalId in scene.missing_elements


def test_site_terrain_is_an_obstacle_not_an_omission(tmp_path):
    m = Model()
    site = m.element("IfcSite", "ground", m.place((0, 0, -1)), m.shape(m.box((5, 5, 0.5))))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert site.GlobalId in meshes(scene)


@pytest.mark.parametrize("identifier", ["Clearance", "Reference", "Lighting", "CoG"])
def test_a_non_body_representation_is_not_an_obstacle(tmp_path, identifier):
    m = Model()
    zone = m.box((0.6, 1.0, 1.0))
    zone.Position = m.axes((0, -1.0, 0))
    element = with_representations(m, "wc", body(m, [m.box((0.6, 0.5, 0.4))]),
                                   body(m, [zone], identifier))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    z = meshes(scene)[element.GlobalId][0][:, 2]
    assert (z.min(), z.max()) == pytest.approx((-0.5, 0.0))
    assert not scene.missing_elements


def test_an_unrecognised_representation_is_reported(tmp_path):
    m = Model()
    element = with_representations(m, "wc", body(m, [m.box((0.6, 0.5, 0.4))]),
                                   body(m, [m.box((1, 1, 1))], "Surface"))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert element.GlobalId in scene.missing_elements


def relate(m, kind, **ends):
    m.f.create_entity(kind, GlobalId=ifcopenshell.guid.new(), **ends)


@pytest.mark.parametrize("case", ["flat", "empty", "projection", "whole"])
def test_a_feature_that_is_not_applied_marks_its_host(tmp_path, case):
    m = Model()
    wall = m.element("IfcWall", "wall", m.place((0, 0, 0)), m.shape(m.box((3, 0.1, 2.5))))
    host = wall
    if case == "whole":  # the opening belongs to an aggregate, the geometry to its part
        host = m.element("IfcWall", "whole", m.place((0, 0, 0)))
        relate(m, "IfcRelAggregates", RelatingObject=host, RelatedObjects=[wall])
    if case == "projection":
        feature = m.element("IfcProjectionElement", "pilaster", m.place((1, -0.4, 0)),
                            m.shape(m.box((0.3, 0.4, 2.5))))
        relate(m, "IfcRelProjectsElement", RelatingElement=host, RelatedFeatureElement=feature)
    else:
        shape = None if case == "empty" else m.shape(m.box((0.9, 0.2, 0.0)))
        opening = m.element("IfcOpeningElement", "door", m.place((1, -0.05, 0)), shape)
        relate(m, "IfcRelVoidsElement", RelatingBuildingElement=host,
               RelatedOpeningElement=opening)
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert wall.GlobalId in scene.missing_elements


def test_a_working_opening_leaves_the_wall_complete(tmp_path):
    m = Model()
    wall = m.element("IfcWall", "wall", m.place((0, 0, 0)), m.shape(m.box((3, 0.1, 2.5))))
    opening = m.element("IfcOpeningElement", "door", m.place((1, -0.05, 0)),
                        m.shape(m.box((0.9, 0.2, 2.1))))
    relate(m, "IfcRelVoidsElement", RelatingBuildingElement=wall, RelatedOpeningElement=opening)
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert not scene.missing_elements
    assert nearest(scene, g.sphere((1.45, 1, -0.05), 0.05)).clearance > 0.3


def test_a_sealed_cavity_is_not_solid(tmp_path):
    m = Model()
    inner = m.box((3.8, 3.8, 2.8))
    inner.Position = m.axes((0.1, 0.1, 0.1))
    room = m.element("IfcFurniture", "room", m.place((0, 0, 0)), m.shape(m.f.create_entity(
        "IfcBooleanResult", Operator="DIFFERENCE", FirstOperand=m.box((4, 4, 3)),
        SecondOperand=inner), "CSG"))
    cup = m.element("IfcFurniture", "cup", m.place((2, 2, 0.1)), m.shape(m.box((0.06, 0.06, 0.1))))
    scene = load_ifc(m.save(tmp_path / "a.ifc"))
    assert not scene.missing_elements
    middle = nearest(scene, g.sphere((2, 1.5, -2), 0.05), ignore=(cup.GlobalId,))
    assert middle.node == room.GlobalId and middle.clearance > 1
    assert {c.name: c.status for c in validate(scene)}["intersecting_solids"] == "unknown"
