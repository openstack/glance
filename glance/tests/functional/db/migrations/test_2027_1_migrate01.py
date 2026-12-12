# Copyright 2027 Cloud&Heat Technologies GmbH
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

import datetime

from oslo_db.sqlalchemy import test_fixtures
from oslo_db.sqlalchemy import utils as db_utils

from glance.db.sqlalchemy.alembic_migrations import data_migrations
from glance.tests.functional.db import test_migrations
import glance.tests.utils as test_utils


class Test2027_1Migrate01Mixin(test_migrations.AlembicMigrationsMixin):

    def _get_revisions(self, config):
        return test_migrations.AlembicMigrationsMixin._get_revisions(
            self, config, head='2027_1_expand01')

    def _pre_upgrade_2027_1_expand01(self, engine):
        images = db_utils.get_table(engine, 'images')
        image_properties = db_utils.get_table(engine, 'image_properties')
        now = datetime.datetime.now()

        # inserting image records
        # image_1: valid legacy image from Cinder
        image_1 = dict(deleted=False,
                       created_at=now,
                       status='active',
                       min_disk=0,
                       min_ram=0,
                       container_format='bare',
                       disk_format='raw',
                       visibility='private',
                       id='image_1')
        with engine.connect() as conn, conn.begin():
            conn.execute(images.insert().values(image_1))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_1',
                    name='cinder_encryption_key_id',
                    value='eeb11646-e072-4307-b554-5418518fb925')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_1',
                    name='cinder_encryption_key_deletion_policy',
                    value='on_image_deletion')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

        # image_2: legacy image with non-raw disk_format
        image_2 = dict(deleted=False,
                       created_at=now,
                       status='active',
                       min_disk=0,
                       min_ram=0,
                       container_format='bare',
                       disk_format='qcow2',
                       visibility='private',
                       id='image_2')
        with engine.connect() as conn, conn.begin():
            conn.execute(images.insert().values(image_2))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_2',
                    name='cinder_encryption_key_id',
                    value='eeb11646-e072-4307-b554-5418518fb925')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_2',
                    name='cinder_encryption_key_deletion_policy',
                    value='on_image_deletion')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

        # image_3: legacy image with existing
        image_3 = dict(deleted=False,
                       created_at=now,
                       status='active',
                       min_disk=0,
                       min_ram=0,
                       container_format='bare',
                       disk_format='raw',
                       visibility='private',
                       id='image_3')
        with engine.connect() as conn, conn.begin():
            conn.execute(images.insert().values(image_3))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_3',
                    name='cinder_encryption_key_id',
                    value='eeb11646-e072-4307-b554-5418518fb925')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_3',
                    name='cinder_encryption_key_deletion_policy',
                    value='on_image_deletion')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_3',
                    name='os_encrypt_format',
                    value='CUSTOM_FORMAT')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

        # image_4: image with only cinder_encryption_key_deletion_policy
        image_4 = dict(deleted=False,
                       created_at=now,
                       status='active',
                       min_disk=0,
                       min_ram=0,
                       container_format='bare',
                       disk_format='raw',
                       visibility='private',
                       id='image_4')
        with engine.connect() as conn, conn.begin():
            conn.execute(images.insert().values(image_4))

        temp = dict(deleted=False,
                    created_at=now,
                    image_id='image_4',
                    name='cinder_encryption_key_deletion_policy',
                    value='on_image_deletion')
        with engine.connect() as conn, conn.begin():
            conn.execute(image_properties.insert().values(temp))

    def _check_2027_1_expand01(self, engine, data):
        images = db_utils.get_table(engine, 'images')
        image_properties = db_utils.get_table(engine, 'image_properties')

        with engine.connect() as conn:
            image_rows = conn.execute(
                images.select().order_by(images.c.id)
            ).fetchall()
            props_rows = conn.execute(
                image_properties.select().order_by(image_properties.c.id)
            ).fetchall()

        self.assertEqual(8, len(props_rows))

        # run data migrations
        data_migrations.migrate(engine, release='2027_1')

        with engine.connect() as conn:
            image_rows = conn.execute(
                images.select().order_by(images.c.id)
            ).fetchall()
            props_rows = conn.execute(
                image_properties.select().order_by(image_properties.c.id)
            ).fetchall()

        # two new 'os_encrypt_format' rows are added, while keeping one
        # existing 'os_encrypt_format' row from image_3
        self.assertEqual(10, len(props_rows))

        for row in image_rows:
            # check that container_format is updated correctly
            if row.id == 'image_1':
                self.assertEqual('luks', row.container_format)
                self.assertEqual('raw', row.disk_format)
            elif row.id == 'image_2':
                # non-raw disk_format will not receive a luks override
                self.assertEqual('bare', row.container_format)
                self.assertEqual('qcow2', row.disk_format)
            elif row.id == 'image_3':
                self.assertEqual('luks', row.container_format)
                self.assertEqual('raw', row.disk_format)
            elif row.id == 'image_4':
                # image without *_key_id is not eligible for a luks override
                self.assertEqual('bare', row.container_format)
                self.assertEqual('raw', row.disk_format)

        for row in props_rows:
            # check that only 'os_encrypt_*' property names remain
            self.assertIn(row.name, [
                'os_encrypt_key_id', 'os_encrypt_key_deletion_policy',
                'os_encrypt_format'])
            # check that 'os_encrypt_format' is added if it didn't exist but
            # preserves its value when it was already defined (image_3)
            if row.name == 'os_encrypt_format':
                if row.image_id in ['image_1', 'image_2']:
                    self.assertEqual('LUKSv1', row.value)
                elif row.image_id == 'image_3':
                    self.assertEqual('CUSTOM_FORMAT', row.value)
            # image_4 should not receive 'os_encrypt_format' and should not
            # have any '*_key_id' added to it, only its '*_deletion_policy'
            # is renamed
            if row.image_id == 'image_4':
                self.assertNotIn(row.name, [
                    'os_encrypt_key_id', 'os_encrypt_format',
                    'cinder_encryption_key_deletion_policy',
                    'cinder_encryption_key_id'])


class Test2027_1Migrate01MySQL(
    Test2027_1Migrate01Mixin,
    test_fixtures.OpportunisticDBTestMixin,
    test_utils.BaseTestCase,
):
    FIXTURE = test_fixtures.MySQLOpportunisticFixture


class Test2027_1PostgresSQL(
    Test2027_1Migrate01Mixin,
    test_fixtures.OpportunisticDBTestMixin,
    test_utils.BaseTestCase,
):
    FIXTURE = test_fixtures.PostgresqlOpportunisticFixture
