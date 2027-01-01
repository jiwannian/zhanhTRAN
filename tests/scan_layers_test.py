"""Synthetic PDF regressions for separate text, image and annotation layers."""
import copy
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pymupdf as fitz
from PIL import Image, ImageDraw

from tests.flow_geometry_test import parser, renderer


class ScanLayersTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root/'source.pdf'

    def parse(self):
        d = parser.parse_document(self.source, self.root/'parsed')
        d['translated_pages'] = copy.deepcopy(d['pages'])
        return d

    def annotated(self):
        with fitz.open() as pdf:
            page = pdf.new_page(width=450,height=280)
            page.insert_text((35,42),'Native text must stay in this paragraph.')
            page.add_freetext_annot((25,29,330,66),'Old inline translation')
            page.add_freetext_annot((12,230,436,268),'Old duplicate footer')
            page.add_highlight_annot(fitz.Rect(35,30,92,45))
            page.insert_text((200,255),'Page 24')
            pdf.save(self.source)

    def test_annotation_is_neither_translated_nor_copied(self):
        self.annotated()
        before = self.source.read_bytes()
        d = self.parse()
        self.assertNotIn('Old',str(d['pages']))
        self.assertIn('Page 24',d['markdown'])
        d['translated_pages'][0]['blocks'][0]['text']='正常正文'
        output = renderer.export_pdfs(self.source,d,self.root/'results')
        self.assertEqual(output['report']['excluded_freetext'],[{'page':1,'count':2}])
        with fitz.open(output['translated']) as pdf:
            p = pdf[0]
            self.assertEqual([a.type[1] for a in p.annots()],['Highlight'])
            self.assertIn('正常正文',p.get_text())
            self.assertIn('Page 24',p.get_text())
            self.assertNotIn('Old',p.get_text())
        self.assertEqual(before,self.source.read_bytes())

    def test_ambiguous_legacy_cache_requires_new_parse(self):
        self.annotated()
        d = self.parse()
        d['pages'][0].pop('layout_revision')
        d['pages'][0]['blocks'][0]['text'] += ' Old inline translation'
        with self.assertRaisesRegex(ValueError,'PDF_LAYOUT_REPARSE') as raised:
            renderer.export_pdfs(self.source,d,self.root/'results')
        self.assertEqual(raised.exception.layout_failure['region'],'p1-b1')
        self.assertFalse(list((self.root/'results').glob('*.pdf')))

    def test_hidden_text_inside_native_table_is_excluded(self):
        with fitz.open() as pdf:
            p = pdf.new_page()
            for x in (40,180,320):
                p.draw_line((x,80),(x,160))
            for y in (80,120,160):
                p.draw_line((40,y),(320,y))
            for x,y,s in [(45,100,'Reference'),(185,100,'Value'),(45,140,'Description'),(185,140,'Active')]:
                p.insert_text((x,y),s)
            p.insert_text((185,144),'Hidden duplicate',render_mode=3)
            pdf.save(self.source)
        d = self.parse()
        table = next(b for b in d['pages'][0]['blocks'] if b['type']=='table')
        self.assertEqual(table['rows'],[['Reference','Value'],['Description','Active']])
        self.assertNotIn('Hidden',str(d['pages']))

    def test_scan_table_keeps_unruled_rows_and_deduplicates_recognition(self):
        lines = [{'text':text,'confidence':.99,'bbox':[40,y,180,y+12]}
                 for text,y in [('Heading',20),('First row',40),('First row',41),('Second row',60)]]
        table = {'type':'table','extraction':'img2table+rapidocr','bbox':[30,15,185,78],
                 'cells':[[[30,15,185,78]]],'rows':[['Heading\nFirst row\nSecond row']]}
        with patch.object(parser,'ocr_lines',return_value=lines),patch.object(parser,'image_tables',return_value=[table]):
            f,t = parser.image_blocks(Image.new('RGB',(210,100),'white'),self.root,'a.png',
                                      [0,0,210,100],[],scan_hints=[])
        self.assertTrue(t['positioned_ocr'])
        self.assertEqual([l['text'] for l in f['layout_lines']],['Heading','First row','Second row'])
        self.assertEqual([l['bbox'][1] for l in f['layout_lines']],[20,40,60])

    def test_hidden_dashes_and_visible_underline_are_not_math(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((42,85),'---',fontsize=16,render_mode=3)
            page.insert_text((42,85),'Note: More information is provided in the following section.',fontsize=12)
            page.draw_rect((42,86,67,86.6),color=None,fill=(0,0,0))
            pdf.save(self.source)
        d = self.parse()
        b = d['pages'][0]['blocks'][0]
        self.assertNotIn('---',b['text'])
        self.assertNotIn('inline_math',b)
        d['translated_pages'][0]['blocks'][0]['text']='注：请参阅下文。'
        output = renderer.export_pdfs(self.source,d,self.root/'results')
        with fitz.open(output['translated']) as pdf:
            self.assertIn('注：',pdf[0].get_text())
            self.assertNotIn('Note',pdf[0].get_text())

    def test_outdented_continuation_does_not_erase_marker(self):
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((82,85),'(1)  Begin the paragraph with an inset first line.',fontsize=12)
            page.insert_text((45,99),'The remaining text starts at the full left margin.',fontsize=12)
            pdf.save(self.source)
        d = self.parse()
        b = d['pages'][0]['blocks'][0]
        self.assertEqual(len(b['source_lines']),2)
        self.assertGreater(b['first_line_indent'],45)
        d['translated_pages'][0]['blocks'][0]['translation_text']='第一段译文。'*6
        output = renderer.export_pdfs(self.source,d,self.root/'results')
        with fitz.open(output['translated']) as pdf:
            self.assertEqual(pdf[0].get_text().count('(1)'),1)
            self.assertNotIn('remaining',pdf[0].get_text())

    def test_fields_are_not_joined_across_gutters(self):
        def line(x,y,text,size=11):
            return {'bbox':[x,y,x+80,y+size],'spans':[{'text':text,'size':size}]}
        fields = [line(20,20,'Subject: Report'),line(200,20,'Date: May'),
                  line(20,34,'on structures'),line(200,34,'Author: T')]
        groups = parser.split_header_columns({'lines':fields},11)
        self.assertEqual([len(g['lines']) for g in groups],[2,1,1])
        titles = [line(20,20,'Agency'),line(200,25,'Circular',30),line(20,34,'Department')]
        self.assertEqual(len(parser.split_header_columns({'lines':titles},11)),2)

    def scan(self, crossing=False, rotation=0):
        image = Image.new('RGB',(600,320),(224,244,235))
        draw = ImageDraw.Draw(image)
        for x in range(90,476,19):
            draw.rectangle((x,96,x+10,120), fill='black')
        draw.line((38,133,557,133),fill='black',width=2)
        if crossing:
            draw.line((20,108,570,108),fill='black',width=3)
        buf = io.BytesIO()
        image.save(buf,format='PNG')
        with fitz.open() as pdf:
            page = pdf.new_page(width=300,height=160)
            page.insert_image(page.rect,stream=buf.getvalue())
            page.insert_text((45,60),'Sample searchable image text',render_mode=3,fontsize=14)
            page.set_rotation(rotation)
            pdf.save(self.source)
        lines = [{'text':'Samplesearchableimagetext','confidence':.99,'bbox':[86,90,488,126]}]
        with patch.object(parser,'ocr_lines',return_value=lines),patch.object(parser,'image_tables',return_value=[]):
            d = self.parse()
        self.assertEqual(len(d['pages'][0]['blocks']),1)
        figure = d['translated_pages'][0]['blocks'][0]
        self.assertEqual(figure['layout_lines'][0]['text'],'Sample searchable image text')
        figure['layout_lines'][0]['text']='示例'
        return renderer.export_pdfs(self.source,d,self.root/'results',order='translated-left')

    def test_searchable_scan_restores_background_and_keeps_rule(self):
        output = self.scan(rotation=90)
        self.assertEqual(len(output['report']['placements']),1)
        with fitz.open(output['translated']) as pdf:
            p = pdf[0]
            self.assertEqual(p.rotation,90)
            p.set_rotation(0)
            self.assertEqual(p.get_text().count('示例'),1)
            self.assertNotIn('searchable',p.get_text())
            for _,mask,*_ in p.get_images():
                if mask:
                    self.assertEqual(pdf.xref_get_key(mask,'ColorSpace')[1],'/DeviceGray')
            pix = p.get_pixmap(matrix=fitz.Matrix(2,2))
            pixels = np.frombuffer(pix.samples,np.uint8).reshape(320,600,3)
            self.assertLess(np.abs(pixels[97:119,200:469].astype(int)-[224,244,235]).max(),3)
            self.assertLess(pixels[133,195:475].max(),35)
        with fitz.open(output['bilingual']) as pdf:
            self.assertEqual(pdf[0].get_text().count('示例'),1)

    def test_line_through_label_keeps_original_pixels(self):
        output = self.scan(crossing=True)
        self.assertEqual(len(output['report']['retained_image_regions']),1)
        with fitz.open(output['translated']) as new, fitz.open(self.source) as old:
            self.assertEqual(new[0].get_pixmap().samples,old[0].get_pixmap().samples)
            self.assertNotIn('示例',new[0].get_text())

    def test_clipped_image_is_not_squashed_into_visible_region(self):
        with fitz.open() as pdf:
            p = pdf.new_page(width=300,height=250)
            p.insert_text((20,30),'Caption for a cropped illustration')
            image = Image.new('RGB',(400,200),'white')
            buf = io.BytesIO()
            image.save(buf,format='PNG')
            p.insert_image((40,50,240,150),stream=buf.getvalue())
            xref = p.get_contents()[-1]
            pdf.update_stream(xref,b'q 40 110 200 80 re W n\n'+pdf.xref_stream(xref)+b'\nQ')
            pdf.save(self.source)
        with patch.object(parser,'ocr_lines',return_value=[]) as engine,patch.object(parser,'image_tables',return_value=[]):
            d = self.parse()
        self.assertEqual(engine.call_args.args[0].size,(400,160))
        figure = next(b for b in d['pages'][0]['blocks'] if b['type']=='figure')
        self.assertEqual(figure['bbox'],[40,60,240,140])
