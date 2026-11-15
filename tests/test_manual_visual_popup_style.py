"""Only popup appearance/controls; no Application, controller, database or producer start."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import tkinter as tk
from tkinter import ttk
import unittest
from mini_hq.gui import Application
from mini_hq.operations_ui import VisualRunChoice

PROJECT=Path(__file__).resolve().parents[4]

class PopupStyleTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw()
        Application._style(SimpleNamespace(root=self.root))
    def tearDown(self):
        self.root.update_idletasks();self.root.destroy()
    def dialog(self,kind,number):
        dialog=kind.__new__(kind);tk.Toplevel.__init__(dialog,self.root)
        dialog.number=number;frame=tk.Frame(dialog);frame.pack();dialog.body(frame)
        self.root.update_idletasks()
        return dialog,frame
    def contrast(self,foreground,background):
        def luminance(color):
            values=[v/65535 for v in self.root.winfo_rgb(color)]
            linear=[v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in values]
            return sum(v*w for v,w in zip(linear,(.2126,.7152,.0722)))
        first,second=sorted((luminance(foreground),luminance(background)))
        return (second+.05)/(first+.05)
    def test_original_reproduces_global_dark_ttk_over_light_tk_dialog(self):
        spec=importlib.util.spec_from_file_location('mini_hq._original_popup_style',PROJECT/'mini_hq/operations_ui.py')
        original=importlib.util.module_from_spec(spec);spec.loader.exec_module(original)
        dialog,frame=self.dialog(original.VisualRunChoice,'3001')
        try:
            style=ttk.Style(self.root);widgets=frame.winfo_children()
            labels=[w for w in widgets if isinstance(w,ttk.Label)]
            radios=[w for w in widgets if isinstance(w,ttk.Radiobutton)]
            self.assertTrue(labels);self.assertEqual(len(radios),2)
            for widget in labels+radios:
                inherited=style.lookup(widget.cget('style') or widget.winfo_class(),'background')
                self.assertEqual(self.root.winfo_rgb(inherited),self.root.winfo_rgb(style.lookup('.','background')))
                self.assertNotEqual(self.root.winfo_rgb(inherited),self.root.winfo_rgb(frame.cget('background')))
        finally:dialog.destroy()
    def test_all_four_popups_match_dialog_and_radio_states_are_readable(self):
        style=ttk.Style(self.root)
        global_before=(style.lookup('.','background'),style.lookup('.','foreground'))
        for number in ('3001','3002','3003','3004'):
            dialog,frame=self.dialog(VisualRunChoice,number)
            try:
                background=frame.cget('background')
                labels=[w for w in frame.winfo_children() if isinstance(w,tk.Label)]
                radios=[w for w in frame.winfo_children() if isinstance(w,tk.Radiobutton)]
                self.assertTrue(labels);self.assertEqual(len(radios),2)
                self.assertEqual([w.cget('text') for w in radios],['Full Pipeline','Visual Only'])
                self.assertFalse(any(isinstance(w,(ttk.Label,ttk.Radiobutton)) for w in frame.winfo_children()))
                for widget in labels+radios:
                    self.assertEqual(self.root.winfo_rgb(widget.cget('background')),self.root.winfo_rgb(background))
                    self.assertGreaterEqual(self.contrast(widget.cget('foreground'),background),4.5)
                for radio in radios:
                    radio.invoke();self.root.update_idletasks()
                    self.assertEqual(dialog.choice.get(),radio.cget('value'))
                    self.assertGreaterEqual(self.contrast(radio.cget('activeforeground'),radio.cget('activebackground')),4.5)
                    self.assertGreaterEqual(self.contrast(radio.cget('foreground'),radio.cget('selectcolor')),4.5)
            finally:dialog.destroy()
        self.assertEqual((style.lookup('.','background'),style.lookup('.','foreground')),global_before)
    def test_choices_and_existing_injury_phase_results_remain_functional(self):
        for number in ('3001','3002','3003','3004'):
            dialog,frame=self.dialog(VisualRunChoice,number)
            try:
                self.assertFalse(dialog.validate())
                radios=[w for w in frame.winfo_children() if isinstance(w,tk.Radiobutton)]
                combo=[w for w in frame.winfo_children() if isinstance(w,ttk.Combobox)]
                self.assertEqual(len(combo),1 if number in ('3003','3004') else 0)
                for phase in ('WEDNESDAY','SATURDAY','ON_DEMAND') if combo else (None,):
                    if combo:dialog.phase.set(phase)
                    for radio in radios:
                        radio.invoke();self.assertTrue(dialog.validate());dialog.apply()
                        self.assertEqual(dialog.result,dict(choice=radio.cget('value'),phase=phase))
            finally:dialog.destroy()
