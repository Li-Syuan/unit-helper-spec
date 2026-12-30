import json
import unittest
from unittest.mock import Mock

from desktop_app.report_drafts import extract_draft,looks_like_report
from desktop_app.gateways import GatewayError


class DraftTests(unittest.TestCase):
    def test_schema_and_no_execution(self):
        client=Mock();client._complete.return_value=json.dumps({'query_id':'DEMO03','time_hhmm':'08:00','frequency':'daily','date_mode':'previous_day','category':'A','questions':[]})
        result=extract_draft('每天八點查昨天 A 類數量合計',client)
        self.assertEqual(result['time_hhmm'],'08:00')
        schema=client._complete.call_args.kwargs['response_format']['json_schema']
        self.assertTrue(schema['strict']);self.assertFalse(schema['schema']['additionalProperties'])
        self.assertNotIn('anyOf',json.dumps(schema['schema']))
        client.close.assert_not_called()

    def test_invalid_fields_and_secret_error_rejected(self):
        for raw in ('not json','{}',json.dumps({'query_id':'SQL','secret':'private'}),json.dumps({'query_id':'DEMO03','time_hhmm':'25:00','frequency':'daily','date_mode':'previous_day','category':'A','questions':[]})):
            client=Mock();client._complete.return_value=raw
            with self.assertRaises(GatewayError) as error:extract_draft('每天查資料',client)
            self.assertNotIn('private',str(error.exception))

    def test_bounds_and_intent(self):
        client=Mock()
        for text in ('','x'*2001):
            with self.assertRaises(GatewayError):extract_draft(text,client)
        client._complete.assert_not_called()
        self.assertTrue(looks_like_report('每天八點查資料寫日報'))
        self.assertFalse(looks_like_report('你好'))
