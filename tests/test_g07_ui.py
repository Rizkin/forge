import os, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))

import json, shutil, subprocess
@unittest.skipUnless(shutil.which('node'),'Node required for DOM-constructor regression')
class UIRegression(unittest.TestCase):
    def node(self,js):
        r=subprocess.run(['node','-e',js],capture_output=True,text=True,check=True)
        return json.loads(r.stdout)
    def test_gate_actions_are_not_inside_hidden_live_cell(self):
        source=(ROOT/'ui/actions.js').read_text()
        js="const h=(tag,attrs,...kids)=>({tag,attrs:attrs||{},kids:kids.flat(Infinity)});"+\
           "const doc={querySelector:()=>null};const need={};const screen={task:()=>null,gates:()=>null};"+\
           "const gate=new Function('document','NEED','SCREEN','h','pill',"+json.dumps(source+";return gateRow({task:'P-01',gate:'G3',node:'g3'});")+")(doc,need,screen,h,()=>null);"+\
           "console.log(JSON.stringify(gate));"
        gate=self.node(js)
        actions=gate['kids'][-1]
        self.assertEqual(actions['attrs']['class'],'gate-actions')
        self.assertEqual(sum(k['tag']=='button' for k in actions['kids']),2)
        css=(ROOT/'ui/style.css').read_text()
        self.assertIn('.row .gate-actions{grid-column:1/-1;display:flex}',css)
    def test_selected_node_has_distinct_keyboard_outline(self):
        css=(ROOT/'ui/style.css').read_text()
        self.assertIn('.node[aria-pressed=true]:focus-visible{outline:3px solid var(--work)',css)
    def test_edit_guard_protects_only_editable_controls_in_view(self):
        source=(ROOT/'ui/app.js').read_text(encoding='utf-8')
        start=source.index('function editingControl()');end=source.index('function render(navigated)',start)
        fn=source[start:end]
        js="let document={activeElement:{matches:()=>true,closest:s=>s==='#view'}};"+fn+\
           "const a=editingControl();document.activeElement={matches:()=>true,closest:()=>null};const b=editingControl();"+\
           "document.activeElement={matches:()=>false,closest:()=>true};console.log(JSON.stringify([a,b,editingControl()]));"
        self.assertEqual(self.node(js),[True,False,False])

if __name__ == '__main__': unittest.main()
