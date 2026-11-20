.. -*- rst -*-

Stores
******

Multi-store backend support allows for storing copies of an image in multiple places.

Delete image from store
~~~~~~~~~~~~~~~~~~~~~~~

.. rest_method::  DELETE /v2/stores/{store_id}/{image_id}

This API allows you to delete a copy of the image from a specific store.
*(Since Image API v2.10)*

.. note::
    * This API will not allow deletion of the last location for an image.

Normal response codes: 204

Error response codes: 400, 401, 403, 404, 409

Request
-------

.. rest_parameters:: images-parameters.yaml

   - store_id: store-in-path
   - image_id: image_id-in-path


.. _image-temp-url:

Get a temporary URL for image data
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

.. rest_method::  GET /v2/stores/{store_id}/{image_id}/tempurl

*(Since Image API v2.19)*

Returns a URL that reads the data of an image straight from one of its
stores, without going through the Image service and without any other
credential, until it expires.

The store must hold a copy of the image and give temporary URLs: see
``temp_url_enabled`` in the :ref:`store discovery <store-discovery-call>`. The
caller needs the ``generate_image_temp_url`` policy, given by default to
admins and to the ``service`` role, on the user token or on a service
token, and must also pass ``download_image`` and ``download_from_store``
with the user token, which is the only one that grants access to the image.

Anyone holding the URL can read the image until ``expires_at``: the
response is not cached, and the URL is not logged nor sent in
notifications.

Normal response codes: 200

Error response codes: 400, 401, 403, 404, 405, 409

- ``400``: the store does not exist on this node.
- ``403``: the caller can see the image but does not pass one of the
  policies above.
- ``404``: multiple stores are not enabled, the image does not exist, the
  caller can not see it, or the store holds no copy of it.
- ``405``: the request method is not ``GET``.
- ``409``: the store does not give temporary URLs, or the image is not
  ``active``. The policies are checked first, so a caller who does not pass
  them gets ``403`` or ``404`` whatever the image status.

Request
-------

.. rest_parameters:: images-parameters.yaml

   - store_id: store-in-path
   - image_id: image_id-in-path

This call does not allow a request body.

Response Parameters
-------------------

.. rest_parameters:: images-parameters.yaml

   - image_id: image_id-in-body
   - store_id: store_id-in-body
   - temp_url: temp_url
   - expires_at: expires_at

Response Example
----------------

.. literalinclude:: samples/stores-temp-url-response.json
   :language: json
