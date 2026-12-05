import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from is2_re.coursework import create_course_project, sheet_actions
from is2_re.docx_report import ReportOptions, TEMPLATE_PATH, write_docx_report
from is2_re.specifications import add_primary_link
from is2_re import i18n


class DocxReportTests(unittest.TestCase):
    def setUp(self):
        self.doc = create_course_project('Тема проекта', 'Корневое действие')
        action = self.doc.add_action('Элементарное действие', action_type='0', parent_id='1', symbol='122', level=2, number=1)
        obj = self.doc.add_object('Деталь')
        parameter = self.doc.add_parameter({'name':'Диаметр', 'sign':'d', 'group':'5', 'number':'1', 'o':obj})
        add_primary_link(self.doc, action, parameter, '*')

    def test_export_has_editable_forms_images_and_no_model_mutation(self):
        before = self.doc.to_bytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.docx'
            write_docx_report(self.doc, path)
            document = Document(path)
            text = '\n'.join(p.text for p in document.paragraphs)
            cells = '\n'.join(cell.text for table in document.tables for row in table.rows for cell in row.cells)
            self.assertIn('ИДБ-24-17', cells)
            self.assertIn('Тема проекта', cells)
            self.assertIn('Форма C', text)
            self.assertNotIn('Харин', text)
            self.assertGreaterEqual(len(document.inline_shapes), 1)
            tables = [[[cell.text for cell in row.cells] for row in table.rows] for table in document.tables]
            self.assertTrue(any(row[:2] == ['A5.1', 'Диаметр'] for table in tables for row in table))
            self.assertTrue(any('Код ПД1' in table[0] for table in tables))
            self.assertIsNone(ZipFile(path).testzip())
        self.assertEqual(self.doc.to_bytes(), before)

    def test_docx_static_text_uses_the_selected_language(self):
        previous = i18n.get_language()
        try:
            i18n.set_language("en", persist=False)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "localized-report.docx"
                write_docx_report(self.doc, path, ReportOptions(diagrams=False, forms=False, matrix=False, placeholders=True))
                document = Document(path)
                text = "\n".join(paragraph.text for paragraph in document.paragraphs)
                self.assertIn("Data schema", text)
                self.assertNotIn("Схема данных", text)
        finally:
            i18n.set_language(previous, persist=False)

    def test_title_page_is_the_template_and_is_filled(self):
        template = Document(str(TEMPLATE_PATH))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.docx'
            write_docx_report(self.doc, path, ReportOptions(author='Иванов И. И.', group='ИДБ-24-01', topic='Моя тема',
                                                            diagrams=False, forms=False, matrix=False, placeholders=False))
            report = Document(path)
        cells = '\n'.join(cell.text for table in report.tables for row in table.rows for cell in row.cells)
        for value in ('Иванов И. И.', 'ИДБ-24-01', 'Моя тема', 'Гаврилова С.А.', '09.03.04 Программная инженерия'):
            self.assertIn(value, cells)
        self.assertNotIn('ИДБ-24-17', cells)
        self.assertEqual(len(report.tables), len(template.tables))
        self.assertEqual([p.text for p in template.paragraphs[:6]], [p.text for p in report.paragraphs[:6]])

    def test_each_sheet_is_one_picture_with_a_caption_starting_from_the_root(self):
        child = self.doc.add_action('Составное действие', action_type='2', parent_id='1', symbol='122', level=2, number=2)
        self.doc.add_action('Вложенное', action_type='0', parent_id=child, symbol='122', level=3, number=1)
        self.doc.add_action('Вложенное 2', action_type='0', parent_id=child, symbol='122', level=3, number=2)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'report.docx'
            write_docx_report(self.doc, path, ReportOptions(forms=False, matrix=False, placeholders=False))
            document = Document(path)
        sheets = sheet_actions(self.doc)
        self.assertGreaterEqual(len(sheets), 2)
        text = [p.text for p in document.paragraphs]
        self.assertIn('1. Функциональная диаграмма (декомпозиция)', text)
        captions = [t for t in text if t.startswith('Рисунок ')]
        self.assertEqual(len(captions), len(sheets))
        self.assertIn('Декомпозиция корневого', captions[0])
        self.assertTrue(all('Декомпозиция действия' in c for c in captions[1:]))
        joined = '\n'.join(text)
        for banned in ('Полная диаграмма', 'Часть '):
            self.assertNotIn(banned, joined)

    def test_selection_and_cannot_overwrite_source(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'source.is2'
            path.write_bytes(b'original')
            with self.assertRaises(ValueError):
                write_docx_report(self.doc, path, source_path=path)
            self.assertEqual(path.read_bytes(), b'original')
            out = path.with_suffix('.docx')
            write_docx_report(self.doc, out, ReportOptions(diagrams=False, forms=True, matrix=False, placeholders=False))
            document = Document(out)
            self.assertEqual(len(document.tables), len(Document(str(TEMPLATE_PATH)).tables) + 5)


if __name__ == '__main__':
    unittest.main()
