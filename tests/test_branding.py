"""Bundled icons and Windows identity, independent of the working directory."""
import base64
import os
import struct
import tempfile
import unittest

from desktop_app import branding
from desktop_app.web_app import application_html


class BrandingTests(unittest.TestCase):
    def test_ico_sizes_and_png_transparent_corners(self):
        for folder in (branding.ASSETS, branding.ASSETS/'light'):
            with self.subTest(folder=folder): self.check_icon_pack(folder)

    def check_icon_pack(self, folder):
        data=(folder/'qa-agent.ico').read_bytes()
        reserved,kind,count=struct.unpack_from('<HHH',data)
        self.assertEqual((reserved,kind,count),(0,1,7))
        sizes=[]
        for i in range(count):
            width,height,colors,reserved,planes,depth,length,offset=struct.unpack_from('<BBBBHHII',data,6+i*16)
            width=width or 256; height=height or 256; sizes.append(width)
            self.assertEqual(width,height); self.assertEqual(depth,32)
            self.assertEqual(data[offset:offset+8],b'\x89PNG\r\n\x1a\n')
            self.assertEqual(data[offset:offset+length],(folder/f'qa-agent-{width}.png').read_bytes())
        self.assertEqual(sizes,[16,24,32,48,64,128,256])
        # Use the same Windows runtime as the WebView2 host to decode the actual PNGs.
        import clr
        clr.AddReference('System.Drawing')
        from System.Drawing import Bitmap
        for size in sizes:
            image = Bitmap(str(folder / f'qa-agent-{size}.png'))
            try:
                self.assertEqual((image.Width, image.Height), (size, size))
                self.assertEqual(image.GetPixel(0, 0).A, 0)
                self.assertGreater(image.GetPixel(size // 2, size // 2).A, 0)
            finally:
                image.Dispose()

    def test_webview_embeds_both_bundled_icons_from_another_directory(self):
        self.assertTrue(branding.set_windows_identity())
        self.assertEqual(branding.APP_NAME, 'QA agent')
        self.assertEqual(branding.APP_ID, 'QAagent.UnitHelper.Desktop')
        with tempfile.TemporaryDirectory() as folder:
            cwd = os.getcwd()
            try:
                os.chdir(folder)
                html = application_html()
            finally:
                os.chdir(cwd)
        self.assertIn(branding.APP_NAME, html)
        for directory in (branding.ASSETS, branding.ASSETS / 'light'):
            data = (directory / 'qa-agent-64.png').read_bytes()
            self.assertIn('data:image/png;base64,' + base64.b64encode(data).decode('ascii'), html)
        self.assertNotIn('__BRAND_', html)
