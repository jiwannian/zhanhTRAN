"""Native callouts, parallel axis labels and unrelated prose in one PDF."""
import copy
from pathlib import Path
import tempfile
import unittest

import pymupdf as fitz

from tests.fixed_layout_test import check_fixed, parser, renderer


TRANSLATIONS = {
    'Level 1:':'第 1 级：', 'Level 2:':'第 2 级：',
    'Small marks allowed':'允许有轻微痕迹',
    'Inspect before the next flight':'在下次飞行前检查，必要时立即修理',
    'Limit':'限制载荷', 'Lower boundary':'下边界', 'Upper boundary':'上边界',
    'Increasing severity':'严重程度递增',
}


def diagram_source(path,rotation=0,conflict=False):
    with fitz.open() as doc:
        p = doc.new_page(width=430,height=320)
        def centered(x,y,text,size=9):
            p.insert_text((x-fitz.get_text_length(text,fontsize=size)/2,y),text,fontsize=size)
        p.insert_text((22,26),'Normal text preceding the illustration remains ordinary prose.')
        for box in ((79,44,209,83),(250,165,405,212)):
            p.draw_rect(box,fill=(.84,.92,.95),color=None)
            p.draw_rect(box,width=.6)
        centered(144,59,'Level 1:',10)
        centered(144,73,'Small marks allowed')
        centered(327,178,'Level 2:',10)
        centered(327,191,'Inspect before')
        centered(327,202,'the next flight')
        p.draw_line((40,119),(205,119))
        p.draw_line((40,119),(40,154))
        p.draw_line((40,154),(219,154))
        p.draw_line((80,217),(227,217))
        p.draw_polyline([(227,217),(221,214),(221,220)],fill=(0,0,0))
        centered(134,115,'Limit')
        for x,key,word in [(94,'LB','Lower'),(190,'UB','Upper')]:
            centered(x,166,word)
            centered(x,177,'boundary')
            centered(x,190,'('+key+')',10)
        centered(141,213,'Increasing severity',10)
        if conflict:
            p.draw_line((128,99),(128,120))
        centered(211,252,'Figure 7 - Synthetic relationship',11)
        p.set_rotation(rotation)
        doc.save(path)


def check_diagram(case,document,result):
    blocks = document['pages'][0]['blocks']
    by_text = {b['text']:b for b in blocks if b.get('diagram')}
    case.assertEqual(set(by_text),set(TRANSLATIONS)|{'(LB)','(UB)'})
    case.assertEqual(document['pages'][0]['layout_revision'],3)
    case.assertEqual(len(blocks),len(by_text)+2)
    for key,word in [('(LB)','Lower'),('(UB)','Upper')]:
        case.assertEqual(by_text[key]['diagram']['group'],by_text[word+' boundary']['diagram']['group'])
    case.assertFalse(result['report'].get('retained_diagram_regions'))
    placements = {p['ids'][0]:p for p in result['report']['placements']}
    with fitz.open(result['translated']) as pdf:
        p = pdf[0]
        p.set_rotation(0)
        for text,translation in TRANSLATIONS.items():
            b = by_text[text]
            pos = placements[b['id']]
            area = fitz.Rect(pos['fixed_bbox'])
            case.assertEqual(pos['alignment'],'center')
            case.assertEqual(pos['source_bbox'],b['fixed_bbox'])
            if 'frame' in b['diagram']:
                case.assertTrue(fitz.Rect(b['diagram']['frame']).contains(area))
            if text=='Limit':
                case.assertAlmostEqual(pos['font_size'],9,delta=.05)
                case.assertGreater(area.width,fitz.Rect(b['fixed_bbox']).width)
                case.assertLess(area.y1,119)
            if text=='Increasing severity':
                case.assertLess(pos['ink_bbox'][3],217)
            visible = p.get_text(clip=area+(-1,-3,1,3))
            case.assertIn(renderer.normalize(translation),renderer.normalize(visible))
        case.assertEqual(p.get_text().count('(LB)'),1)
        case.assertEqual(p.get_text().count('(UB)'),1)
        case.assertNotIn('Inspect before',p.get_text())


class VectorDiagramTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root/'diagram.pdf'

    def parse(self,**kwargs):
        diagram_source(self.source,**kwargs)
        doc = parser.parse_document(self.source,self.root/'parse')
        doc['translated_pages'] = copy.deepcopy(doc['pages'])
        for b in doc['translated_pages'][0]['blocks']:
            b['text'] = TRANSLATIONS.get(b['text'],b['text'])
        return doc

    def test_callouts_and_axes_in_both_outputs(self):
        doc = self.parse(rotation=90)
        result = renderer.export_pdfs(self.source,doc,self.root/'out')
        check_fixed(self,self.source,doc,result)
        check_diagram(self,doc,result)

    def test_writer_block_that_crosses_both_columns_and_frame(self):
        diagram_source(self.source)
        with fitz.open(self.source) as f:
            page = parser.PageAnalysis(f[0])
            rows = [line for b in page.native['blocks'] for line in b['lines']]
            page.native['blocks'] = [{'type':0,'lines':rows,'bbox':parser.bounds_of(rows)}]
            blocks,_ = parser.pdf_page(page,self.root,[])
            self.assertEqual({b['text'] for b in blocks if b.get('diagram')},
                             set(TRANSLATIONS)|{'(LB)','(UB)'})
            self.assertEqual(len(blocks),len(TRANSLATIONS)+4)

    def test_ambiguous_cache_is_rejected_with_page_and_region(self):
        doc = self.parse()
        for p in (doc['pages'][0],doc['translated_pages'][0]):
            p['layout_revision'] = 2
            p['blocks'] = [{'type':'paragraph','text':'Mixed','id':'mixed','bbox':[55,155,395,215]}]
        with self.assertRaisesRegex(ValueError,'PDF_LAYOUT_REPARSE') as error:
            renderer.export_pdfs(self.source,doc,self.root/'out')
        self.assertEqual(error.exception.layout_failure['region'],'mixed')
        self.assertEqual(error.exception.layout_failure['failed_page'],1)
        self.assertFalse(list((self.root/'out').glob('*.pdf')))

    def test_crossing_rule_keeps_only_unsafe_label(self):
        doc = self.parse(conflict=True)
        result = renderer.export_pdfs(self.source,doc,self.root/'out')
        report = result['report']
        block = next(b for b in doc['pages'][0]['blocks'] if b['text']=='Limit')
        self.assertEqual([r['ids'] for r in report['retained_diagram_regions']],[[block['id']]])
        with fitz.open(result['translated']) as f:
            self.assertIn('Limit',f[0].get_text())
            self.assertIn('下边界',f[0].get_text())
            self.assertNotIn('限制载荷',f[0].get_text())

    def test_very_long_translation_stays_in_its_own_callout(self):
        doc = self.parse()
        b = next(b for b in doc['translated_pages'][0]['blocks'] if b['text']=='允许有轻微痕迹')
        b['text'] *= 50
        b['diagram']['area'] = [0,0,430,320]
        result = renderer.export_pdfs(self.source,doc,self.root/'out')
        entry = next(p for p in result['report']['placements'] if p['ids']==[b['id']])
        self.assertLess(entry['scale'],.5)
        self.assertTrue(fitz.Rect(b['diagram']['frame']).contains(fitz.Rect(entry['ink_bbox'])))
        with fitz.open(result['translated']) as f:
            self.assertIn(b['text'],renderer.normalize(f[0].get_text()))

    def test_ordinary_border_does_not_make_a_diagram(self):
        with fitz.open() as f:
            p=f.new_page()
            p.draw_rect((50,70,305,124))
            p.insert_text((60,100),'This is an ordinary paragraph within a border.')
            blocks,_ = parser.pdf_page(p,self.root,[])
            self.assertFalse(any(b.get('diagram') for b in blocks))

    def test_white_text_remains_visible_on_dark_frames(self):
        with fitz.open() as f:
            p = f.new_page()
            for x in (40,200):
                p.draw_rect((x,60,x+135,98),color=(0,0,0),fill=(.1,.1,.2))
                p.insert_text((x+28,82),'Light on dark',color=(1,1,1))
            f.save(self.source)
        doc = parser.parse_document(self.source,self.root/'parse')
        doc['translated_pages'] = copy.deepcopy(doc['pages'])
        for b in doc['translated_pages'][0]['blocks']:
            b['text'] = '白色文字'
        out = renderer.export_pdfs(self.source,doc,self.root/'out')
        with fitz.open(out['translated']) as f:
            spans = [s for b in f[0].get_text('dict')['blocks'] for l in b['lines']
                     for s in l['spans'] if '白色文字' in s['text']]
            self.assertEqual([s['color'] for s in spans],[0xffffff,0xffffff])
