import os,sys,pathlib,base64,json,unittest
os.environ['QT_QPA_PLATFORM']='windows'
base=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(base.parents[1]))
from PySide6.QtWidgets import QApplication,QScrollBar
from PySide6.QtCore import QObject,Signal,Qt,QEvent,QPoint,QPointF,QCoreApplication
from PySide6.QtGui import QKeyEvent,QFontMetrics,QWheelEvent,QContextMenuEvent,QInputMethodEvent
from PySide6.QtTest import QTest
from shiboken6 import isValid
from modules.terminal_widgets.native_view import NativeTerminalView
class Bridge(QObject):
 output=Signal(str);control=Signal(str)
 def __init__(self):super().__init__();self.calls=[]
 def input(self,value):self.calls.append(('input',value))
 def resize(self,*value):self.calls.append(('resize',value))
 def ack(self,value):self.calls.append(('ack',value))
 def copy(self,value):self.calls.append(('copy',value))
 def requestPaste(self):self.calls.append(('requestPaste',))
 def selectionChanged(self,value):self.calls.append(('selection',value))
 def openUrl(self,value):self.calls.append(('openUrl',value))
 def contextMenu(self,*value):self.calls.append(('contextMenu',value))
 def zoom(self,value):self.calls.append(('zoom',value))
 def findRequested(self):self.calls.append(('findRequested',))
class Tests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):cls.app=QApplication.instance() or QApplication([])
 def setUp(self):
  self.bridge=Bridge();self.view=NativeTerminalView(self.bridge,library_path=base.parents[1]/'bin/router_terminal/winbox_terminal.dll')
  self.view.setAttribute(Qt.WA_DontShowOnScreen);self.view.resize(800,480);self.view.show();self.app.processEvents();self.control('state',connected=True);self.bridge.calls.clear()
 def tearDown(self):
  self.view.dispose();self.view.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete);self.app.processEvents()
 def control(self,action,**value):self.bridge.control.emit(json.dumps(dict(action=action,**value)))
 def feed(self,data):self.bridge.output.emit(base64.b64encode(data).decode('ascii'))
 def text(self):return self.view.terminal_text().strip()
 def inputs(self):return ''.join(c[1] for c in self.bridge.calls if c[0]=='input')
 def test_repeated_menu_edits_match_full_repaint(self):
  import random
  self.view._dll.wb_colors(self.view._pointer,0xffdddddd,0xff1d2126)
  self.feed(('\x1b[?25l'+('\u9891\u6bb5\u9009\u62e9\u4e2d\u6587\u83dc\u5355\r\n'*8)).encode())
  self.app.processEvents();self.view.terminal.grab()
  randomizer=random.Random(7812)
  operations=['\u8bf7\u8f93\u5165','abc','\u6267\u884c\u64cd\u4f5c','\x1b[K','\x1b[2K','\x1b[2P','\x1b[2@','\x1b[3X','\x1b[1M','\x1b[1L']
  for step in range(350):
   row=randomizer.randrange(1,10);column=randomizer.randrange(1,36)
   self.feed((f'\x1b[{row};{column}H'+randomizer.choice(operations)).encode());self.app.processEvents()
   before=self.view.terminal.grab().toImage()
   self.view._dll.wb_font(self.view._pointer,14);self.app.processEvents()
   self.assertTrue(before==self.view.terminal.grab().toImage(),f'refresh step {step} differs from full repaint')
 def test_clear_history_and_alternate_screen_pixels(self):
  from PySide6.QtGui import QColor
  self.view._dll.wb_colors(self.view._pointer,0xffdddddd,0xff1d2126)
  for alternate in (False,True):
   with self.subTest(alternate=alternate):
    if alternate:self.feed(b'\x1b[?1049h')
    self.feed(('\x1b[?25l'+('\u4e2d\u6587\u83dc\u5355\r\n'*80)).encode());self.app.processEvents();self.view.terminal.grab()
    bar=self.view.terminal.findChild(QScrollBar);bar.setValue(0)
    self.control('selectAll');self.app.processEvents();self.view.terminal.grab()
    self.bridge.calls.clear();self.control('clear');self.app.processEvents()
    self.assertEqual(self.text(),'');self.assertEqual(self.inputs(),'')
    image=self.view.terminal.grab().toImage().copy(0,0,680,300)
    blank=image.copy();blank.fill(QColor('#1d2126'))
    self.assertTrue(image==blank,'clear left visible text or selection pixels')
 def test_inherited_ui_font_cannot_clip_terminal_glyphs(self):
  previous=self.app.styleSheet();images=[]
  try:
   for stylesheet in ('',"QWidget { font: 24pt 'Microsoft YaHei'; }"):
    self.app.setStyleSheet(stylesheet)
    bridge=Bridge();view=NativeTerminalView(bridge)
    view.setAttribute(Qt.WA_DontShowOnScreen);view.resize(800,480);view.show();self.app.processEvents()
    try:
     view._dll.wb_colors(view._pointer,0xffdddddd,0xff1d2126)
     text='\x1b[?25l\x1b[33m'+('menu \u8bf7\u8f93\u5165\u8981\u6293\u53d6\u7684\u9891\u6bb5\r\n'*4)
     for fragment in text:
      bridge.output.emit(base64.b64encode(fragment.encode()).decode());self.app.processEvents();view.terminal.grab()
     images.append(view.terminal.grab().toImage().copy(0,0,700,160))
    finally:view.dispose();view.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
   self.assertTrue(images[0]==images[1],'global UI font changed terminal glyph pixels')
  finally:self.app.setStyleSheet(previous)
 def test_streamed_wide_glyphs_match_full_repaint(self):
  self.view._dll.wb_colors(self.view._pointer,0xffdddddd,0xff1d2126)
  self.feed(b'\x1b[?25l')
  fragments=['\u8bf7\u8f93\u5165\u8981\u6293\u53d6\u7684\u9891\u6bb5\r\n','\u4e2d\u6587\u83dc\u5355\r\n', '\x1b[1;5H\x1b[K','\x1b[1;5H\u8bf7\u9009\u62e9','\x1b[2;2Htest','\x1b[2;3H\x1b[2P']
  for fragment in fragments:
   with self.subTest(fragment=fragment):
    for byte in fragment.encode():
     self.feed(bytes([byte]));self.app.processEvents();self.view.terminal.grab()
    before=self.view.terminal.grab().toImage()
    self.view._dll.wb_font(self.view._pointer,14);self.app.processEvents()
    after=self.view.terminal.grab().toImage()
    self.assertTrue(before==after,'streamed CJK frame differs from full repaint')
 def test_incremental_moves_match_full_repaint(self):
  for operation in (b'\x1b[3;1H\x1b[2M',b'\x1b[3;1H\x1b[2L',b'\x1b[3;1H\x1b[4P',b'\x1b[3;1H\x1b[4@',b'\x1b[2;10r\x1b[2S'):
   with self.subTest(operation=operation):
    self.view._dll.wb_reset(self.view._pointer)
    self.view._dll.wb_font(self.view._pointer,14)
    self.feed(('\x1b[?25l'+''.join('\x1b[3%dmROW-%02d \u4e2d\u6587\u83dc\u5355\x1b[0m\r\n'%(n%7+1,n) for n in range(12))).encode())
    self.app.processEvents();self.view.terminal.grab()
    self.feed(operation);self.app.processEvents()
    before=self.view.terminal.grab().toImage()
    self.view._dll.wb_font(self.view._pointer,14);self.app.processEvents()
    after=self.view.terminal.grab().toImage()
    self.assertEqual(before.size(),after.size())
    self.assertTrue(before==after,'incremental frame differs from full repaint')
 def test_split_chinese_and_backpressure(self):
  data='\u8def\u7531\u5668'.encode()
  for byte in data:self.feed(bytes([byte]))
  self.assertEqual(self.text(),'\u8def\u7531\u5668');self.assertEqual(sum(c[1] for c in self.bridge.calls if c[0]=='ack'),len(data))
 def test_keys_and_disconnected_input(self):
  QTest.keyClick(self.view.terminal,Qt.Key_Delete);self.assertEqual(self.inputs(),'\x1b[3~')
  self.control('state',connected=False);self.bridge.calls.clear();QTest.keyClick(self.view.terminal,Qt.Key_A);self.assertEqual(self.inputs(),'')
 def test_paste_confirmation_entry(self):
  QTest.keyClick(self.view.terminal,Qt.Key_V,Qt.ControlModifier);self.assertIn(('requestPaste',),self.bridge.calls);self.assertEqual(self.inputs(),'')
  self.feed(b'\x1b[?2004h');self.control('paste',text='fixture');self.assertEqual(self.inputs(),'\x1b[200~fixture\x1b[201~')
 def test_find_and_copy_chinese(self):
  self.feed('prefix \u8def\u7531\u5668 end'.encode());self.control('find',text='\u8def\u7531\u5668');self.assertEqual(self.view.terminal_text(True),'\u8def\u7531\u5668')
  self.control('copy');self.assertIn(('copy','\u8def\u7531\u5668'),self.bridge.calls)
 def test_wrapped_copy_and_link(self):
  url='http://192.0.2.1/'+('a'*120);self.feed(url.encode());self.control('selectAll');self.assertEqual(self.view.terminal_text(True).strip(),url)
  self.view._dll.wb_clear_selection(self.view._pointer)
  fm=QFontMetrics(self.view.terminal.font());point=QPoint(fm.horizontalAdvance('W')*4,fm.height()+fm.height()//2)
  self.assertEqual(self.view._link_at(point),url)
 def test_wrapped_find_and_repeat(self):
  columns,rows=self.view._size
  self.feed(('a'*(columns-3)+'needle').encode());self.control('find',text='needle');self.assertEqual(self.view.terminal_text(True),'needle')
  self.control('find',text='needle');self.assertEqual(self.view.terminal_text(True),'needle')
 def test_resize_preserves_wrapped_text(self):
  text='fixture-'+('a'*180);self.feed(text.encode());self.control('theme',fontSize=18,light=True);self.app.processEvents();self.assertEqual(self.text(),text)
 def test_link_click(self):
  url='http://192.0.2.1/cap/example.cap';self.feed(url.encode());fm=QFontMetrics(self.view.terminal.font())
  QTest.mouseClick(self.view.terminal,Qt.LeftButton,pos=QPoint(fm.horizontalAdvance('W')*3,fm.height()//2));self.app.processEvents()
  self.assertIn(('openUrl',url),self.bridge.calls);self.assertEqual(self.inputs(),'')
 def test_context_menu(self):
  self.app.sendEvent(self.view.terminal,QContextMenuEvent(QContextMenuEvent.Mouse,QPoint(5,5)));self.assertTrue(any(c[0]=='contextMenu' for c in self.bridge.calls))
 def test_zoom_both_directions(self):
  for delta in (120,-120):
   e=QWheelEvent(QPointF(10,10),QPointF(10,10),QPoint(),QPoint(0,delta),Qt.NoButton,Qt.ControlModifier,Qt.NoScrollPhase,False)
   self.app.sendEvent(self.view.terminal,e)
  self.assertEqual([c for c in self.bridge.calls if c[0]=='zoom'],[('zoom',1),('zoom',-1)])
 def test_clear_preserves_paste_mode(self):
  self.feed(b'\x1b[?2004hhello');self.control('clear');self.assertEqual(self.text(),'');self.control('paste',text='ok');self.assertEqual(self.inputs(),'\x1b[200~ok\x1b[201~')
 def test_ime_commit(self):
  e=QInputMethodEvent();e.setCommitString('\u4e2d\u6587');self.app.sendEvent(self.view.terminal,e);self.assertEqual(self.inputs(),'\u4e2d\u6587')
 def test_alternate_menu_ignores_normal_history(self):
  self.feed(b'normal history\r\n'*100)
  self.view.terminal.findChild(QScrollBar).setValue(0)
  self.feed(b'\x1b[?1049h\x1b[2J\x1b[Hmenu')
  self.assertEqual(self.text(),'menu')
  self.control('selectAll');self.assertEqual(self.view.terminal_text(True).strip(),'menu')
  self.feed(b'\x1b[?1049l');self.assertIn('normal history',self.text())
 def test_font_resize(self):
  self.control('theme',fontSize=18,light=True);self.app.processEvents();self.assertEqual(self.view.terminal.font().pixelSize(),18)
  self.assertTrue(any(c[0]=='resize' for c in self.bridge.calls))
 def test_themes_four_scale_levels(self):
  previous=self.app.styleSheet()
  try:
   for theme in ('light','dark'):
    self.app.setStyleSheet((base.parents[1]/'themes/page_partials'/('packet_capture_'+theme+'.qss')).read_text(encoding='utf-8'))
    bridge=Bridge();view=NativeTerminalView(bridge,library_path=base.parents[1]/'bin/router_terminal/winbox_terminal.dll')
    view.setAttribute(Qt.WA_DontShowOnScreen);view.resize(800,480);view.show()
    try:
     for percent in (100,125,150,175):
      bridge.control.emit(json.dumps({'action':'theme','fontSize':round(14*percent/100),'light':theme=='light'}))
      bridge.output.emit(base64.b64encode('\x1b[33m\u4e2d\u6587 menu 1/2/3\x1b[0m\r\n'.encode()).decode('ascii'))
      self.app.processEvents();image=view.terminal.grab().toImage()
      self.assertEqual(image.pixelColor(image.width()//2,image.height()-20).name(),'#1d2126')
      self.assertGreater(view._size[0],10);self.assertGreater(view._size[1],5)
      if percent==100:image.save(str(base.parents[1]/'tmp/terminal-evaluation'/('terminal-'+theme+'.png')))
    finally:view.dispose();view.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
  finally:self.app.setStyleSheet(previous)
 def test_real_page_uses_native_bridge(self):
  from types import SimpleNamespace
  from modules.main_pages.packet_capture.openwrt.router_terminal_page import RouterTerminalPage
  class Owner(QObject):
   openwrtSnapshotChanged=Signal(object)
  class Service(QObject):
   output=Signal(str);statusChanged=Signal(str)
   def __init__(self):
    super().__init__();self.owner=Owner();self.owner.is_busy=False;self.state='idle';self.active=False
    self.ssh=SimpleNamespace(connected=False,_client=None);self.ack=0
   def resize(self,*args):pass
   def send(self,value):pass
   def acknowledge(self,value):self.ack+=value
  service=Service();page=RouterTerminalPage(service)
  try:
   page._load_view();self.assertTrue(page.ready);self.assertIsInstance(page.view,NativeTerminalView)
   service.output.emit(base64.b64encode(b'page fixture').decode('ascii'))
   self.assertEqual(page.view.terminal_text().strip(),'page fixture');self.assertEqual(service.ack,12)
   page.clear_button.click();self.app.processEvents();self.assertEqual(page.view.terminal_text().strip(),'')
  finally:page.dispose();page.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
 def test_release_unsubscribes(self):
  self.view.dispose();self.bridge.calls.clear();self.feed(b'ignored');self.assertEqual(self.bridge.calls,[])
if __name__=='__main__':unittest.main(verbosity=2)
