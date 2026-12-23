from .inputs import Experiment, Fixture
from .records import (
    Check, Contact, Event, Human, Joint, Node, Outcome, Patch, Sample, Scene,
    Status, Task, Trajectory, Transform, Trial,
)

MODELS = (Experiment, Fixture, Scene, Joint, Human, Task, Trial, Trajectory,
          Check, Outcome, Patch, Event)
