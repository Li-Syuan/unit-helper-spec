import copy
import tempfile
import unittest
from unittest.mock import Mock

from desktop_app.authentication import AuthorizedQueries, LoginSession
from desktop_app.config import DEFAULT
from desktop_app.core import dumps, stamp
from desktop_app.deep_tools import catalog, lessons, run_tool
from desktop_app.web_session import WebSession
from tests.test_authentication import grant


class DeepToolsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.session = WebSession(directory=folder.name, config=copy.deepcopy(DEFAULT),
                                  start_scheduler=False)
        self.addCleanup(self.session.close)
        self.engine = self.session.engine
        self.engine.assistant_router = Mock(side_effect=AssertionError('unexpected model request'))

    def test_exact_local_numbers_without_model_or_task(self):
        self.assertEqual(catalog(self.engine, 'demo')[0]['id'], 'numbers')
        result = run_tool(self.engine, 'demo', 'numbers', {
            'values': '999999999999999999999999999999.99\t1.30\r\n0.01\t-0.25'})
        self.assertEqual(result['numeric_totals'], {
            'A': '1000000000000000000000000000000.00', 'B': '1.05',
            '差額_B減A': '-999999999999999999999999999998.95'})
        self.assertNotIn('1.30', dumps(result))
        self.assertIn('2 筆', result['summary'])
        self.assertEqual(run_tool(self.engine, 'demo', 'numbers', {
            'values': '.11\n\n-0.02\n'})['numeric_totals'], {'A': '0.09'})
        self.engine.assistant_router.assert_not_called()
        self.assertEqual(self.session.store.tasks(), [])

    def test_invalid_input_refused_without_echo(self):
        for value in ('1', '1 2\n3', '1\t\n2\t', 'a b\n1 2', '1,000\n2',
                      '=1+2\n3', '1e8\n2', 'NaN\nInfinity', '1 2 3\n4 5 6',
                      '1\n' + '9' * 81, '1\n' * 25001, 'SECRET'):
            with self.subTest(value=value[:10]), self.assertRaises(ValueError) as error:
                run_tool(self.engine, 'demo', 'numbers', {'values': value})
            self.assertNotIn('SECRET', str(error.exception))
        for tool, params in (('sql', {}), ('numbers', {'values': '1\n2', 'extra': True}),
                             ('query:DEMO02', {'sql': 'SELECT 1'})):
            with self.assertRaises(ValueError):
                run_tool(self.engine, 'demo', tool, params)
        with self.assertRaises(ValueError):
            run_tool(self.engine, 'missing', 'numbers', {'values': '1\n2'})

    def test_demo_query_range_limit_and_no_parameters_or_detail_in_summary(self):
        items = catalog(self.engine, 'demo')
        self.assertEqual([t['id'] for t in items if t['enabled']],
                         ['numbers', 'query:DEMO01', 'query:DEMO02', 'query:DEMO03'])
        params = dict(from_date='2026-01-01', to_date='2026-01-02', category='A')
        result = run_tool(self.engine, 'demo', 'query:DEMO02', params)
        self.assertIn('本機合成', result['source'])
        self.assertIn('75 筆', result['summary'])
        self.assertEqual(set(result['numeric_totals']), {'amount'})
        for private in ('2026-01', 'order_id', 'category', '20260101'):
            self.assertNotIn(private, dumps(result))
        with self.assertRaisesRegex(ValueError, '條件'):
            run_tool(self.engine, 'demo', 'query:DEMO01', dict(params, to_date='2026-01-01'))
        with self.assertRaisesRegex(ValueError, '截斷'):
            run_tool(self.engine, 'demo', 'query:DEMO01', dict(params, to_date='2026-01-22'))
        self.engine.assistant_router.assert_not_called()
        self.assertEqual(self.session.store.tasks(), [])

    def _company(self):
        profiles = self.session.profiles
        profiles.set_endpoint('https://synthetic.example.test/v1')
        profiles.set_wire_mode('assistants')
        return profiles.save('合成助理', 'asst_synthetic')

    def _gateway(self):
        login = LoginSession(grant())
        self.addCleanup(login.close)
        adapter = Mock()
        columns = [dict(name='private', type='text'), dict(name='amount', type='decimal')]
        adapter.catalog.return_value = [dict(id='Q01', name='核准金額', columns=columns,
            parameters={'limit': dict(type='integer', label='筆數', min=1, max=100)})]
        adapter.run.return_value = dict(
            query_ref={'id': 'Q01', 'secret': 'PRIVATE'}, parameters={'secret': 'PRIVATE'},
            source_label='PRIVATE', row_count=2, truncated=False, columns=copy.deepcopy(columns),
            rows=[['PRIVATE', '1.01'], {'private': 'PRIVATE', 'amount': '2.1'}])
        gateway = AuthorizedQueries(adapter, login)
        self.engine.query_catalog = gateway.catalog
        self.engine.query_validator = gateway.validate
        self.engine.query_runner = gateway.run
        return adapter, login

    def test_no_demo_fallback_or_unauthorized_template(self):
        pid = self._company()
        self.assertFalse(catalog(self.engine, pid)[1]['enabled'])
        with self.assertRaises(ValueError):
            run_tool(self.engine, pid, 'query:DEMO01', {})
        adapter, login = self._gateway()
        self.assertFalse(catalog(self.engine, 'demo')[1]['enabled'])
        self.assertEqual(catalog(self.engine, pid)[1]['id'], 'query:Q01')
        adapter.run.assert_not_called()
        for target, values in [('demo', {'limit': '2'}), (pid, {'limit': '0'}),
                               (pid, {'limit': True}), (pid, {'limit': 2, 'sql': 'anything'})]:
            with self.assertRaises(ValueError):
                run_tool(self.engine, target, 'query:Q01', values)
        adapter.validate.side_effect = ValueError('PRIVATE')
        with self.assertRaises(ValueError) as error:
            run_tool(self.engine, pid, 'query:Q01', {'limit': '2'})
        self.assertNotIn('PRIVATE', str(error.exception))
        adapter.validate.side_effect = None
        login.close()
        with self.assertRaises(ValueError):
            run_tool(self.engine, pid, 'query:Q01', {'limit': 2})
        adapter.run.assert_not_called()

    def test_company_template_is_authority_and_no_raw_results_or_exceptions(self):
        pid = self._company()
        adapter, _ = self._gateway()

        def run():
            return run_tool(self.engine, pid, 'query:Q01', {'limit': '2'})

        result = run()
        self.assertEqual(result['numeric_totals'], {'amount': '3.11'})
        self.assertNotIn('PRIVATE', dumps(result))
        self.assertNotIn('private', dumps(result))
        adapter.validate.assert_called_once_with('Q01', {'limit': 2})
        adapter.run.assert_called_once_with('Q01', {'limit': 2})
        valid = adapter.run.return_value
        for count in (0, 1):
            adapter.run.return_value = dict(valid, rows=valid['rows'][:count], row_count=count)
            self.assertEqual(run()['numeric_totals'], {})
        for change in (dict(query_ref={'id': 'DEMO01'}), dict(row_count=3),
                       dict(columns=[dict(name='private', type='integer'), valid['columns'][1]]),
                       dict(rows=[['PRIVATE', 1.2], ['PRIVATE', '1']])):
            adapter.run.return_value = dict(valid, **change)
            with self.assertRaises(ValueError):
                run()
        adapter.run.side_effect = RuntimeError('PRIVATE')
        with self.assertRaises(ValueError) as error:
            run()
        self.assertNotIn('PRIVATE', str(error.exception))
        self.engine.assistant_router.assert_not_called()

    def test_lessons_count_distinct_jobs_only_same_profile_revision_and_no_content(self):
        binding = dict(profile_id='demo', revision=1)
        store = self.session.store
        self.assertEqual(lessons(store, binding), [])
        with store.connection() as db:
            def job(tid, error='', *, planner=binding, state='failed', rounds=0):
                payload = {'workflow': {'planner': planner, 'agent': {'version': 3}, 'goal': 'PRIVATE'}}
                db.execute("""INSERT INTO tasks(id,kind,state,payload,request_hash,created_at,error)
                              VALUES(?,'workflow',?,?,?,?,?)""",
                           (tid, state, dumps(payload), 'hash', stamp(), error + '：PRIVATE'))
                for n in range(1, rounds + 1):
                    step = dumps({'definition': {'action': 'assess', 'round': n}})
                    reply = dumps({'decision': {'decision': 'revise', 'reason': 'PRIVATE'}})
                    db.execute("INSERT INTO workflow_steps VALUES(?,?,?,'succeeded',?,?,'')",
                               (tid, str(n), n, step, reply))
            job('a', 'AGENT_ACTION_LIMIT')
            job('b', 'AGENT_REQUEST_LIMIT')
            job('c', 'AGENT_NEEDS_INPUT')
            job('d', 'AGENT_NO_PROGRESS')
            job('e', 'PRIVATE')
            job('f', state='succeeded', rounds=3)
            job('g', state='succeeded', rounds=1)
            job('h', planner=dict(binding, revision=2), rounds=2)
            job('i', planner=dict(binding, profile_id='other'), rounds=2)
            job('j', state='cancelled', rounds=2)
            job('k', state='deleted', rounds=2)
            job('l', state='running', rounds=2)
            job('m', 'AGENT_ROUND_LIMIT', rounds=2)
            job('n', 'qa_deep_1_1 AGENT_TIME_LIMIT')
            for i, code in enumerate(('AGENT_TIME_LIMIT', 'AGENT_CONTEXT_LIMIT', 'AGENT_NEEDS_INPUT')):
                db.execute("INSERT INTO workflow_steps VALUES('n',?,?,'failed',NULL,NULL,?)",
                           (str(i), i, code + '：PRIVATE'))
            job('o')
            db.execute("INSERT INTO workflow_steps VALUES('o','x',1,'interrupted',NULL,NULL,'')")
            db.execute("UPDATE tasks SET payload='bad-json' WHERE id='l'")
            db.execute("UPDATE tasks SET state='failed' WHERE id='l'")
        result = lessons(store, binding)
        self.assertEqual({r['code']: r['count'] for r in result},
                         dict(limit=4, needs_input=2, no_progress=1, failed=1, revision=2, interrupted=1))
        self.assertNotIn('PRIVATE', dumps(result))
        self.assertTrue(all(set(r) == {'code', 'count', 'advice'} for r in result))
