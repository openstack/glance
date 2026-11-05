# Copyright 2015 OpenStack Foundation
# All Rights Reserved.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.

import sqlite3
from unittest import mock

import concurrent.futures
import glance_store
from oslo_config import cfg
from sqlalchemy import exc as sqlalchemy_exc
from taskflow import engines

import glance.async_
from glance.async_ import taskflow_executor
from glance.common.scripts.image_import import main as image_import
from glance import domain
import glance.tests.utils as test_utils

CONF = cfg.CONF
TENANT1 = '6838eb7b-6ded-434a-882c-b344c77fe8df'


class TestTaskExecutor(test_utils.BaseTestCase):

    def setUp(self):
        # NOTE(danms): Makes sure that we have a model set to something
        glance.async_._THREADPOOL_MODEL = None
        glance.async_.set_threadpool_model('native')

        super(TestTaskExecutor, self).setUp()

        glance_store.register_opts(CONF)
        self.config(default_store='file',
                    stores=['file', 'http'],
                    filesystem_store_datadir=self.test_dir,
                    group="glance_store")
        glance_store.create_stores(CONF)

        self.config(engine_mode='serial',
                    group='taskflow_executor')

        self.context = mock.Mock()
        self.task_repo = mock.Mock()
        self.image_repo = mock.Mock()
        self.image_factory = mock.Mock()

        task_input = {
            "import_from": "http://93.184.216.34/image.qcow2",
            "import_from_format": "qcow2",
            "image_properties": {'disk_format': 'qcow2',
                                 'container_format': 'bare'}
        }
        task_ttl = CONF.task.task_time_to_live

        self.task_type = 'import'
        image_id = 'fake-image-id'
        request_id = 'fake_request_id'
        user_id = 'fake_user'
        self.task_factory = domain.TaskFactory()
        self.task = self.task_factory.new_task(self.task_type, TENANT1,
                                               image_id, user_id,
                                               request_id,
                                               task_time_to_live=task_ttl,
                                               task_input=task_input)

        self.executor = taskflow_executor.TaskExecutor(
            self.context,
            self.task_repo,
            self.image_repo,
            self.image_factory)

        self._addrinfo_patcher = mock.patch(
            'glance.common.utils.socket.getaddrinfo',
            return_value=[(None, None, None, None, ('93.184.216.34', 80))])
        self._addrinfo_patcher.start()
        self.addCleanup(self._addrinfo_patcher.stop)

    def test_fetch_an_executor_parallel(self):
        self.config(engine_mode='parallel', group='taskflow_executor')
        pool = self.executor._fetch_an_executor()
        self.assertIsInstance(pool, concurrent.futures.ThreadPoolExecutor)

    def test_fetch_an_executor_serial(self):
        pool = self.executor._fetch_an_executor()
        self.assertIsNone(pool)

    def test_begin_processing(self):
        with mock.patch.object(engines, 'load') as load_mock:
            engine = mock.Mock()
            load_mock.return_value = engine
            self.task_repo.get.return_value = self.task
            self.executor.begin_processing(self.task.task_id)

        # assert the call
        self.assertEqual(1, load_mock.call_count)
        self.assertEqual(1, engine.run.call_count)

    def test_task_fail(self):
        with mock.patch.object(engines, 'load') as load_mock:
            engine = mock.Mock()
            load_mock.return_value = engine
            engine.run.side_effect = RuntimeError
            self.task_repo.get.return_value = self.task
            self.assertRaises(RuntimeError, self.executor.begin_processing,
                              self.task.task_id)
        self.assertEqual('failure', self.task.status)
        self.task_repo.save.assert_called_with(self.task)

    def test_task_fail_limit_exceeded_message(self):
        quota_error = glance.common.exception.LimitExceeded(
            body='image_stage_total is over limit')
        with mock.patch.object(engines, 'load') as load_mock:
            engine = mock.Mock()
            load_mock.return_value = engine
            engine.run.side_effect = quota_error
            self.task_repo.get.return_value = self.task
            self.executor.begin_processing(self.task.task_id)

        self.assertEqual('failure', self.task.status)
        self.assertIn('image_stage_total is over limit', self.task.message)
        self.task_repo.save.assert_called_with(self.task)

    def test_task_init_fail(self):
        with mock.patch.object(self.executor, '_get_flow') as get_flow_mock:
            get_flow_mock.side_effect = RuntimeError('db locked')
            self.task_repo.get.return_value = self.task
            self.executor.begin_processing(self.task.task_id)
        self.assertEqual('failure', self.task.status)
        self.task_repo.save.assert_called_with(self.task)

    def test_fail_task_already_terminal(self):
        self.task.fail('already failed')
        self.task_repo.get.return_value = self.task
        self.task_repo.reset_mock()
        self.executor._fail_task(self.task, 'another failure')
        self.task_repo.save.assert_not_called()

    def test_fail_task_retries_db_lock(self):
        self.task_repo.get.return_value = self.task
        self.task_repo.save.side_effect = [
            sqlalchemy_exc.OperationalError(
                'statement', {},
                sqlite3.OperationalError('database is locked')),
            None,
        ]
        self.executor._fail_task(self.task, 'failed')
        self.assertEqual('failure', self.task.status)
        self.assertEqual(2, self.task_repo.save.call_count)

    def test_task_init_retries_db_lock(self):
        flow = mock.Mock()
        with mock.patch.object(self.executor, '_get_flow') as get_flow_mock:
            get_flow_mock.side_effect = [
                sqlalchemy_exc.OperationalError(
                    'statement', {},
                    sqlite3.OperationalError('database is locked')),
                flow,
            ]
            with mock.patch.object(engines, 'load') as load_mock:
                engine = mock.Mock()
                load_mock.return_value = engine
                self.task_repo.get.return_value = self.task
                self.executor._run(self.task.task_id, self.task.type)
        self.assertEqual(2, get_flow_mock.call_count)
        self.assertEqual(1, engine.run.call_count)
        with mock.patch.object(image_import, 'set_image_data') as import_mock:
            import_mock.side_effect = IOError  # noqa

            self.task_repo.get.return_value = self.task
            self.executor.begin_processing(self.task.task_id)

        self.assertEqual('failure', self.task.status)
        self.task_repo.save.assert_called_with(self.task)
        self.assertEqual(1, import_mock.call_count)

    @mock.patch('stevedore.driver.DriverManager')
    def test_get_flow_with_admin_repo(self, mock_driver):
        admin_repo = mock.MagicMock()
        executor = taskflow_executor.TaskExecutor(self.context,
                                                  self.task_repo,
                                                  self.image_repo,
                                                  self.image_factory,
                                                  admin_repo=admin_repo)
        self.assertEqual(mock_driver.return_value.driver,
                         executor._get_flow(self.task))
        mock_driver.assert_called_once_with(
            'glance.flows', self.task.type,
            invoke_on_load=True,
            invoke_kwds={'task_id': self.task.task_id,
                         'task_type': self.task.type,
                         'context': self.context,
                         'task_repo': self.task_repo,
                         'image_repo': self.image_repo,
                         'image_factory': self.image_factory,
                         'backend': None,
                         'admin_repo': admin_repo,
                         'uri': 'http://93.184.216.34/image.qcow2'})

    @mock.patch('stevedore.driver.DriverManager')
    @mock.patch.object(taskflow_executor, 'LOG')
    def test_get_flow_fails(self, mock_log, mock_driver):
        mock_driver.side_effect = IndexError('fail')
        executor = taskflow_executor.TaskExecutor(self.context,
                                                  self.task_repo,
                                                  self.image_repo,
                                                  self.image_factory)
        self.assertRaises(IndexError, executor._get_flow, self.task)
        mock_log.exception.assert_called_once_with(
            'Task initialization failed: %s', 'fail')
