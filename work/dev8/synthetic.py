"""Small metadata stub for temporary store tests. Never loads Firebird or an SDK."""
from xml.etree import ElementTree as ET


def write_test_info(path):
    from outputs.demo_store import DEMO_GUID
    fields = dict(ProjectName="Examples", ProjectGuid=DEMO_GUID, StoreTypeName="FirebirdStore",
                  TypeName="MasterSCADA.Project.HMI", ProjectConfiguration="MasterPLC", ProjectVersion="1")
    root = ET.Element("PersistProjectInfo")
    for key, value in fields.items():
        ET.SubElement(root, key).text = value
    with path.open("xb") as stream:
        ET.ElementTree(root).write(stream, encoding="utf-8")
