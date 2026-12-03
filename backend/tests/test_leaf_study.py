"""Source identity and native research publication contracts; synthetic fixtures only."""

import json
import threading
from pathlib import Path

import numpy as np
import pytest

from app.core import Access, Settings, UserError
from app.cv import leaf_study
from app.cv.dataset import file_digest
from app.cv.leaf_study_runner import filter_masks
from app.cv.workspace import ModelOpsWorkspace


def test_leaf_source_preserves_manual_values_and_rejects_duplicate_paths(tmp_path):
    folder = tmp_path / "中文 图像"
    folder.mkdir()
    (folder / "叶片.png").write_bytes(b"path validation fixture")
    metadata = folder / "metadata.csv"
    metadata.write_text("file_name,A,W\n叶片.png,5.085,0.9977\n", encoding="utf-8-sig")
    request = leaf_study.LeafImageSource(source_dir=str(folder), metadata_file=metadata.name)
    _, rows = leaf_study.read_images(request)
    assert rows[0]["metadata"] == {"file_name": "叶片.png", "A": "5.085", "W": "0.9977"}
    assert leaf_study.inspect_images(request)["area_unit"] == "pixel²"
    metadata.write_text("file_name,A,W\n叶片.png,1,2\n./叶片.png,3,4\n", encoding="utf-8")
    with pytest.raises(UserError, match="重复"):
        leaf_study.read_images(request)
    metadata.write_text("file_name,A,W\n../outside.png,1,2\n", encoding="utf-8")
    with pytest.raises(UserError):
        leaf_study.read_images(request)
    access = Access()
    with pytest.raises(UserError):
        access.selected_source(str(folder))


def test_leaf_filter_empty_red_and_green_masks():
    mask = np.zeros((40, 40), dtype=bool)
    mask[10:30, 10:30] = True
    image = np.zeros((40, 40, 3), dtype="uint8")
    image[mask] = (255, 0, 0)
    assert filter_masks([{"segmentation": mask}], image, "rgb") == []
    assert filter_masks([], image, "rgb") == []
    image[mask] = (0, 180, 0)
    result = filter_masks([{"segmentation": mask}], image, "rgb")
    assert len(result) == 1
    np.testing.assert_array_equal(result[0]["segmentation"], mask)


def script_params(root: Path, script: str) -> dict:
    data = root / "source.csv"
    data.write_text("A,W\n1,2\n2,4\n3,6\n", encoding="utf-8")
    return {"_job_id": "fixture-script", "op": "image_study_script",
            "request": {"name": "关联研究", "input_file": "source.csv", "script": script},
            "input_sha256": file_digest(data),
            "source": {"id": "fixture-study", "image_count": 3, "subject_count": 0}}


def test_native_analysis_chinese_paths_and_published_evidence(tmp_path):
    root = tmp_path / "研究 工作区"
    root.mkdir()
    params = script_params(root, '''import sys,json
from pathlib import Path
import pandas as pd
from scipy.stats import linregress
source, output=map(Path, sys.argv[1:])
data=pd.read_csv(source)
fit=linregress(data.A,data.W)
(output/'analysis.json').write_text(json.dumps({'tables':[{'title':'线性拟合','rows':[{'n':len(data),'slope':fit.slope,'r':fit.rvalue}]}]}),encoding='utf-8')
data.to_csv(output/'pairs.csv',index=False)
''')
    result = leaf_study.run(root, params, lambda *_: None, threading.Event())
    view = result["study"]
    assert view["kind"] == "script_analysis"
    assert view["summary"]["tables"][0]["rows"][0] == {"n": 3, "slope": 2.0, "r": 1.0}
    assert view["source_study_id"] == "fixture-study"
    assert any(f.endswith("/analysis.py") for f in view["files"])
    execution = json.loads(next(root.glob("results/image-studies/*/execution.json")).read_text("utf-8"))
    assert execution["state"] == "succeeded"
    assert execution["script_sha256"] == view["recipe"]["script_sha256"]
    assert file_digest(root / "source.csv") == params["input_sha256"]
    from app.agent.job_watches import _compact_job

    callback = _compact_job({"id": "job", "title": "研究计算", "state": "succeeded", "message": "已完成",
                             "result": result})
    assert callback["references"]["study_id"] == view["id"]
    assert callback["summary"]["image_count"] == 3
    assert "analysis.py" not in json.dumps(callback)
    from app.capabilities.compute import agent_job_view
    from app.schemas import JobView

    job = {"id": "job", "type": "cv", "title": "研究计算", "state": "succeeded", "progress": 1,
           "message": "已完成", "created_at": "now", "params": params, "result": result}
    # The public API and an Agent status read must both retain the exact study reference.
    serialized = JobView.model_validate(job).model_dump()
    assert serialized["result"]["study_id"] == view["id"]
    assert serialized["result"]["study"]["id"] == view["id"]
    agent = agent_job_view(job).model_dump()
    assert agent["result"]["study_id"] == view["id"]
    assert agent["result"]["study"]["id"] == view["id"]
    assert "script" not in agent["params"]["request"]
    assert "source.csv" in json.dumps(job) and "script" in job["params"]["request"]
    assert len(json.dumps(agent)) < 4000


@pytest.mark.parametrize("script,code", [
    ("raise RuntimeError('contract failure')", "research_execution_failed"),
    ("print('no report')", "research_report_missing"),
    ("import sys; from pathlib import Path; Path(sys.argv[2],'analysis.json').write_text('{\"value\": NaN}')", "research_report_invalid"),
    ("import sys; from pathlib import Path; Path(sys.argv[1]).write_text('changed')", "research_input_changed"),
])
def test_native_analysis_does_not_publish_invalid_outputs(tmp_path, script, code):
    params = script_params(tmp_path, script)
    with pytest.raises(UserError) as error:
        leaf_study.run(tmp_path, params, lambda *_: None, threading.Event())
    assert error.value.code == code
    assert not list(tmp_path.glob("results/image-studies/*/study.json"))
    assert list(tmp_path.glob("results/image-studies/*/execution.json"))


def test_script_submission_only_accepts_registered_inputs_and_valid_python(tmp_path):
    ws = ModelOpsWorkspace(Settings(tmp_path / "settings")).ensure()
    item = ws.add("cv_image_study", {"id": "source", "name": "fixture", "kind": "leaf_extraction",
                                    "created_at": "now", "files": ["registered.csv"]}, identifier="source")
    try:
        for input_file, script, code in [("../outside.csv", "print(1)", "research_input"),
                                          ("registered.csv", "if :", "research_syntax")]:
            with pytest.raises(UserError) as error:
                leaf_study.submit_script(ws, None, item["id"], leaf_study.ResearchScriptRequest(
                    name="test", input_file=input_file, script=script))
            assert error.value.code == code
    finally:
        ws.close()
