..
      Copyright 2025 OpenStack Foundation
      All Rights Reserved.

      Licensed under the Apache License, Version 2.0 (the "License"); you may
      not use this file except in compliance with the License. You may obtain
      a copy of the License at

          http://www.apache.org/licenses/LICENSE-2.0

      Unless required by applicable law or agreed to in writing, software
      distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
      WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
      License for the specific language governing permissions and limitations
      under the License.

Using Image Encryption in Glance
================================

Image encryption allows storing disk images in Glance in encrypted form while
storing the corresponding encryption key in OpenStack's key manager service
Barbican. Encrypted images are decrypted on-demand when they are put in use,
e.g., when creating a Cinder volume based on such image.

This offers protection of the image contents at-rest as well as during transit
of the encrypted form of an image, e.g., during the transfer to a volume host
where it is to be copied into a volume.

.. note:: Currently, image encryption is only directly supported between Glance
          and Cinder, i.e., between images and volumes. Volumes created based
          on encrypted images may be booted from in Nova but booting Nova
          instances directly from encrypted images is not yet supported.

Formats
-------

An encrypted image is a combination of an encryption format, encryption
metadata attached to the image as well as an encryption key secret stored
in Barbican.

Image Encryption Formats
^^^^^^^^^^^^^^^^^^^^^^^^

LUKS
   This format is comprised of raw LUKS encrypted data blocks of a disk.
   It uses container format ``luks`` in conjunction with disk format ``raw``
   or ``gpt``.

QCOW2 with LUKS encryption
   This format uses the encryption feature of QCOW2 which also uses LUKS
   internally.
   It uses container format ``bare`` and disk format ``qcow2``.

Choosing the encryption format
""""""""""""""""""""""""""""""

When deciding on an encryption format, the following things should be
considered:

* The raw LUKS format can be consumed by Cinder natively, which will speed up
  volume creation. In contrast, images in the QCOW2 format must be converted
  within Cinder first. When planning to use volumes, the raw LUKS format is
  likely the better choice.
* When using the raw LUKS format, specifying ``gpt`` may be subject to stricter
  verification (i.e. expecting a genuine GPT header at the start of the
  decrypted payload) but will enable bootable disks to be created from it.
* In contrast to ``gpt``, specifying disk format as ``raw`` for LUKS images
  will allow arbitrary image contents but may be subject to further
  restrictions, especially in Nova, and may not be accepted for certain
  operations.

Encryption Key Encoding
^^^^^^^^^^^^^^^^^^^^^^^

The encryption key stored in Barbican can be of different secret types,
which will influence the way the key is handled during decryption:

Passphrase
   The key stored in Barbican represents the LUKS passphrase directly.
   The Barbican secret type is set to "passphrase" and the key will be directly
   passed to the encryption layer as a LUKS passphrase.

Binary
   The key stored in Barbican is a binary key and needs to be converted to a
   LUKS passphrase separately.
   The Barbican secret type is set to anything other than "passphrase",
   resulting in the key being treated as binary and converted to an ASCII
   character representation using hexadecimal encoding before being passed as
   the LUKS passphrase to the encryption layer.
   OpenStack will always use the Python library function ``binascii.hexlify``
   for conversion.

Image Encryption Metadata
^^^^^^^^^^^^^^^^^^^^^^^^^

Encrypted images will have the following metadata properties:

``os_encrypt_format``
   In addition to the image format, this property specifies further details
   about the encryption format. For example, this property may indicate the
   LUKS version used.

``os_encrypt_key_id``
   The ID of the secret in Barbican that stores the symmetric encryption key.

``os_encrypt_key_deletion_policy``
   If this property is set to ``on_image_deletion``, the secret referenced by
   ``os_encrypt_key_id`` will be deleted when the image is deleted.
   Otherwise, the image will only be deregistered as a secret consumer from
   the secret upon image deletion.

Usage
-----

Prerequisites
^^^^^^^^^^^^^

Before following these instructions, ensure that you have:

* access to a deployment with the Glance, Barbican, and Keystone services;
* a local ``qemu-img`` installation with LUKS support;
* the OpenStackClient image plug-in and the Barbican plug-in for
  OpenStackClient;
* credentials loaded for the project that owns both the image and its
  encryption key.

The encryption key and the unencrypted image remain on the client while the
image is encrypted. Glance only receives the encrypted image and the metadata
that identifies the Barbican secret.

Preparing the encryption key
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The encryption key can either be a passphrase (e.g. ASCII characters) or a
binary key. In case of a binary key, the key will be used in different
representations in different places:

* Barbican secret: the key is uploaded in its original binary form to Barbican
  directly.

* LUKS encryption: the key is converted to an ASCII representation and then
  passed as passphrase to the LUKS encryption. This applies to both raw LUKS
  and encrypted QCOW2 formats.

.. note:: The following procedure describes the conversion for binary keys.
          If you intend to use a passphrase as key directly, you can skip this
          conversion.

When a binary key is used, it must be converted beforehand.
Consider the following 256 bit binary key generated by OpenSSL:

.. code-block:: bash

   openssl rand 32 > enc_key.bin

This key can be converted to the passphrase representation by mimicking the
algorithm used by OpenStack internally:

.. code-block:: bash

   python3 -c 'import binascii, sys; sys.stdout.buffer.write(
     binascii.hexlify(open(sys.argv[1], "rb").read()))' \
     enc_key.bin > enc_key.hex

The resulting ``enc_key.hex`` file will contain the ASCII representation of
the binary key that can be used as passphrase and will need to be passed as
the secret input file for the ``qemu-img`` commands for encryption.

Registering the encryption key in Barbican
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

.. note:: Always upload the encryption key in its original form to Barbican.
          Any converted representation is only to be used for the encryption.

If the encryption key is a passphrase, the secret type ``passphrase`` must be
specified and the passphrase be uploaded directly:

.. code-block:: bash

   echo -n "MyPassphrase1234" > enc_key.key

   SECRET_REF=$(openstack secret store --file enc_key.key \
     --name $KEY_NAME --secret-type passphrase \
     -f value -c 'Secret href')

   SECRET_ID=${SECRET_REF##*/}

(insert a suitable value for ``$KEY_NAME`` to give your key a human-readable
name)

If the encryption key is in binary form, it must be uploaded in its binary
form and the secret type must set to something *other than* ``passphrase``.
The following example uses the ``enc_key.bin`` as created by the OpenSSL
example command from above and chooses the secret type ``symmetric``:

.. code-block:: bash

   SECRET_REF=$(openstack secret store --file enc_key.bin \
     --name $KEY_NAME --secret-type symmetric \
     -f value -c 'Secret href')

   SECRET_ID=${SECRET_REF##*/}

(insert a suitable value for ``$KEY_NAME`` to give your key a human-readable
name)

Encrypting images
^^^^^^^^^^^^^^^^^

Inspect the source image before encrypting it, and confirm that it is an
unencrypted ``raw`` or ``qcow2`` image. Do not encrypt an image twice.

.. code-block:: bash

   qemu-img info "$INPUT_FILE"

LUKS format:

.. code-block:: bash

   qemu-img convert -f raw -O luks \
     --object secret,id=imgKey,file=$KEY_FILE \
     -o key-secret=imgKey \
     -o cipher-alg=aes-256 \
     -o cipher-mode=xts \
     -o hash-alg=sha256 \
     -o ivgen-alg=plain64 \
     -o ivgen-hash-alg=sha256 \
     "$INPUT_FILE" "$ENC_IMG_FILE"

QCOW2 format:

.. code-block:: bash

   qemu-img convert -f raw -O qcow2 \
     --object secret,id=imgKey,file=$KEY_FILE \
     -o encrypt.format=luks \
     -o encrypt.key-secret=imgKey \
     -o encrypt.cipher-alg=aes-256 \
     -o encrypt.cipher-mode=xts \
     -o encrypt.hash-alg=sha256 \
     -o encrypt.ivgen-alg=plain64 \
     -o encrypt.ivgen-hash-alg=sha256 \
     "$INPUT_FILE" "$ENC_IMG_FILE"

To verify that the encrypted image can be unlocked, inspect it again with the
same secret object:

.. code-block:: bash

   IMG="$ENC_IMG_FILE"
   qemu-img info --object secret,id=imgKey,file="$KEY_FILE" \
     --image-opts \
     driver=luks,file.driver=file,file.filename="$IMG",key-secret=imgKey

Parameters:

``$KEY_FILE``
   Path to a file containing the encryption key in passphrase form.

   .. note:: If the encryption key was binary, use the file resulting from the
             ``binascii.hexlify`` conversion as ``$KEY_FILE``, for example
             ``enc_key.hex`` from the example in the key preparation section.

``$INPUT_FILE``
   Path to the unencrypted source image file. It must be a ``raw`` or
   ``qcow2`` image.

``$ENC_IMG_FILE``
   Path to the resulting encrypted image (will be created).

Uploading encrypted images to Glance
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Depending on whether an image was encrypted using the raw LUKS format or
encrypted using QCOW2, different values must be specified for container and
disk format.

For images based on LUKS format:

.. code-block:: bash

   openstack image create --private --file "$ENC_IMG_FILE" \
     --container-format luks \
     --disk-format raw \
     --property os_encrypt_key_id="$SECRET_ID" \
     --property os_encrypt_key_deletion_policy=$DELETION_POLICY \
     --property os_encrypt_format=LUKSv1 \
     "$IMAGE_NAME"

(note: ``--disk-format`` may also be specified as ``gpt``)

For images based on QCOW2 format:

.. code-block:: bash

   openstack image create --private --file "$ENC_IMG_FILE" \
     --container-format bare \
     --disk-format qcow2 \
     --property os_encrypt_key_id="$SECRET_ID" \
     --property os_encrypt_key_deletion_policy=$DELETION_POLICY \
     --property os_encrypt_format=LUKSv1 \
     "$IMAGE_NAME"

Parameters:

``$ENC_IMG_FILE``
   Path to the encrypted image file resulting from the ``qemu-img`` conversion.

``$SECRET_ID``
   The ID of the secret storing the encryption key in Barbican.
   May be retrieved by ``openstack secret list --name $KEY_NAME``.

``$DELETION_POLICY``
   Deletion policy for the secret referenced by ``$SECRET_ID``.
   If the policy is set to ``on_image_deletion``, the secret will be deleted
   when the image is deleted. In any other case (policy unset or different
   value), the secret will be preserved and can be reused.

``$IMAGE_NAME``
   Human-readable name for the image.

Encrypted images must be private because Barbican secrets are project-bound.
Therefore, always pass ``--private`` when creating an encrypted image with
OpenStackClient.

Importing encrypted images
^^^^^^^^^^^^^^^^^^^^^^^^^^

If interoperable image import is enabled, create the image record, stage the
encrypted image, and start a ``glance-direct`` import:

.. code-block:: bash

   IMAGE_ID=$(openstack image create --private \
     --container-format luks --disk-format raw \
     --property os_encrypt_key_id="$SECRET_ID" \
     --property os_encrypt_key_deletion_policy=$DELETION_POLICY \
     --property os_encrypt_format=LUKSv1 \
     -f value -c id "$IMAGE_NAME")

   openstack image stage --file "$ENC_IMG_FILE" "$IMAGE_ID"

   openstack image import --method glance-direct "$IMAGE_ID"

   openstack image show "$IMAGE_ID"

The image conversion plug-in preserves encrypted images instead of converting
them. In particular, it stores images with ``container_format=luks`` unchanged
and does not decrypt encrypted QCOW2 images.

Deleting encrypted images and keys
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Delete the image in the usual way:

.. code-block:: bash

   openstack image delete "$IMAGE_ID"

If ``os_encrypt_key_deletion_policy`` is ``on_image_deletion``, Glance also
deletes the referenced Barbican secret. If the policy is ``do_not_delete``,
delete the secret separately when it is no longer needed:

.. code-block:: bash

   openstack secret delete "$SECRET_REF"

Use ``on_image_deletion`` only when the secret belongs exclusively to the
image being deleted. If several images use the same secret, deleting that key
can make the remaining images unusable.
