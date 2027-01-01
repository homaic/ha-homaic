# Contributing to Homaic for Home Assistant

Thanks for helping. This page covers the three things that help most: reporting a bug, suggesting an idea, and running the tests.

## Report a bug

Open an issue at [github.com/homaic/ha-homaic/issues](https://github.com/homaic/ha-homaic/issues). Include:

- your Home Assistant version and the Homaic version number
- what you expected and what happened
- the device and integration involved, such as a door sensor through ZHA
- the lines from the Home Assistant log that mention Homaic, if you have them

Before you paste anything, remove tokens, passwords, serial numbers and your address.

## Suggest an idea

Open an issue that describes the problem you want solved and what you would like to see. Say which devices or parts of your house it would touch.

## Outside code

We welcome bug reports and ideas. We are not taking outside code yet, so please don't open a pull request with a code change. An issue that describes the change is the most useful way to help.

## When you can expect a reply

We look at issues as we can. We can't promise a reply time yet.

## Run the tests

Use Python 3.13, the version our automated checks use. From the folder you cloned:

```
pip install -r requirements_test.txt
pytest
```

The same tests run automatically on every pull request.

## License

Homaic for Home Assistant is licensed under Apache-2.0. See [LICENSE](LICENSE).
