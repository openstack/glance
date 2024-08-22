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

from oslo_utils import timeutils
from sqlalchemy import MetaData, select, Table, or_, and_

CINDER_KEY = 'cinder_encryption_key_id'
CINDER_DELETION = 'cinder_encryption_key_deletion_policy'
FORMAT_KEY = 'os_encrypt_format'
FORMAT_VALUE = 'LUKSv1'


def has_migrations(engine):
    """Returns true if at least one data row can be migrated.

    Rows can be migrated, when within the image_properties table,
    there are rows with the name 'cinder_encryption_key_id' or
    'cinder_encryption_key_deletion_policy'.
    """
    meta = MetaData()
    image_properties = Table('image_properties', meta, autoload_with=engine)

    with engine.connect() as conn:
        result = conn.execute(
            select(image_properties.c.name).where(
                or_(
                    image_properties.c.name == CINDER_KEY,
                    image_properties.c.name == CINDER_DELETION
                )
            ).limit(1)
        )
        # Fetch the first row to check if any exist
        row = result.fetchone()

    return row is not None


def _rename_cinder_encryption_parameters(engine, image_properties, images):
    """Returns the number of rows, which were updated with new param names.

    Rows of the images and image_properties tables, which describe encrypted
    images and need an update for their property naming. The relevant image
    ids are found in rows of the image_properties table, that contain either:
    'cinder_encryption_key_id' or 'cinder_encryption_key_deletion_policy'.
    In the images table the `container_format` will be set to `luks`
    Rows of the image_properties table with the following names,
    will be updated in this way:
    1. 'cinder_encryption_key_id' changes to 'os_encrypt_key_id'
    2. 'cinder_encryption_key_deletion_policy' changes to
    'os_encrypt_key_deletion_policy'
    """

    with engine.connect() as conn, conn.begin():
        migrated_rows1 = conn.execute(
            images.update().values(
                container_format='luks'
            ).where(
                and_(
                    images.c.id.in_(
                        select(image_properties.c.image_id).where(
                            image_properties.c.name == CINDER_KEY
                        )
                    ),
                    images.c.disk_format == 'raw',
                )
            )
        )

        migrated_rows2 = conn.execute(
            image_properties.update().values(
                name='os_encrypt_key_id'
            ).where(image_properties.c.name == CINDER_KEY)
        )
        migrated_rows3 = conn.execute(
            image_properties.update().values(
                name='os_encrypt_key_deletion_policy'
            ).where(
                image_properties.c.name == CINDER_DELETION
            )
        )
    return (migrated_rows1.rowcount + migrated_rows2.rowcount
            + migrated_rows3.rowcount)


def _augment_os_encrypt_format(engine, image_properties):
    """Returns the number of rows which were inserted for os_encrypt_format.

    Rows in the image_properties table that are added to insert the new
    'os_encrypt_format' property for legacy encrypted images.
    This property is now mandatory for encrypted images and legacy encrypted
    images originally created by Cinder usually lack this property, unless set
    by a user.
    """

    with engine.connect() as conn, conn.begin():
        # collect all IDs of images that are legacy encrypted ones while
        # excluding those that already have the format property defined
        rows_needing_new_property = conn.execute(
            select(image_properties.c.image_id).where(
                and_(
                    image_properties.c.name == CINDER_KEY,
                    image_properties.c.image_id.not_in(
                        select(
                            image_properties.c.image_id
                        ).distinct().where(
                            image_properties.c.name == FORMAT_KEY
                        )
                    )
                )
            )
        )
        ids_needing_new_property = rows_needing_new_property.scalars().all()
        if not ids_needing_new_property:
            return 0

        inserted_rows = conn.execute(
            image_properties.insert(),
            [
                {
                    'image_id': img_id,
                    'name': FORMAT_KEY,
                    'value': FORMAT_VALUE,
                    'created_at': timeutils.utcnow(),
                    'deleted': False
                } for img_id in ids_needing_new_property
            ],
        )

    return inserted_rows.rowcount


def migrate(engine):
    """Return the number of rows migrated."""
    metadata = MetaData()
    image_properties = Table('image_properties', metadata,
                             autoload_with=engine)
    images = Table('images', metadata, autoload_with=engine)

    num_rows = _augment_os_encrypt_format(engine, image_properties)
    num_rows += _rename_cinder_encryption_parameters(engine, image_properties,
                                                     images)

    return num_rows
