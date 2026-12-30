"""Подсказки ограничены текущим изображением и не меняют карточку."""
import json

import pytest

from test_v074_reask_ui import _run


@pytest.mark.parametrize("change", [
    "s.width++", "s.height--", "s.partial=0", "s.marks=null",
    "s.marks[0]=null", "m.char='+'", "m.char='<img>'", "m.box[0]=-1", "m.box[1]=-1",
    "m.box[2]=301", "m.box[3]=221", "m.box[2]=20", "m.box[3]=18", "m.box[2]=21.25",
    "m.box[2]=NaN", "m.box[2]=Infinity", "m.box.push(1)", "s.marks=Array(101).fill(m)",
    "s.width=img.naturalWidth=3073", "s.height=img.naturalHeight=0",
])
def test_reject_bad_frames(tmp_path, change):
    _run(tmp_path, """
const img={naturalWidth:300,naturalHeight:220},m={box:[20,18,30,20],char:"±"};
const s={width:300,height:220,partial:false,marks:[m]};
assert.ok(validSignBoxes(s,img));
""" + change + """
assert.equal(validSignBoxes(s,img),false);
const children=[],host={replaceChildren(){children.length=0},appendChild(e){children.push(e)}};
pdfSignTools(host,{signs:s},img,()=>true);
assert.equal(children.length,1);
assert.ok(children[0].textContent.includes("Не все"));
assert.equal(children[0].onclick,undefined);
""")


@pytest.mark.parametrize("mode", ["normal", "partial", "gone", "image", "closed", "next"])
def test_open_only_this_image(tmp_path, mode):
    _run(tmp_path, "const variant=" + json.dumps(mode) + ";" + """
const img={naturalWidth:300,naturalHeight:220,isConnected:variant!=="gone",
           getAttribute:()=>variant==="image"?"new":"same"};
const signs={width:300,height:220,partial:variant==="partial",marks:[{box:[0,0,20,2],char:"œ"}]};
const children=[],host={replaceChildren(){children.length=0},appendChild(e){children.push(e)}};
const pageSample={image:"same",signs};
const before=JSON.stringify(pageSample), opens=[];
openSignView=(d,i)=>opens.push([d,i]);
pdfSignTools(host,pageSample,img,()=>variant!=="closed");
assert.equal(children.length,signs.partial?2:1);
assert.ok(children[0].textContent.includes("(1)"));
if(variant==="next"){
  pdfSignTools(host,{},img,()=>true);
  assert.deepEqual(children,[]);
}else{
  children[0].onclick();
  assert.deepEqual(opens,["normal","partial"].includes(variant)?[[pageSample,img]]:[]);
}
assert.equal(JSON.stringify(pageSample),before);
assert.deepEqual(requests,[]);
""")
