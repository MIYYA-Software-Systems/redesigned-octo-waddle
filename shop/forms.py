from django import forms


class CheckoutForm(forms.Form):
    idempotency_key = forms.CharField(widget=forms.HiddenInput, max_length=80)
    email = forms.EmailField(label="Email")
    name = forms.CharField(label="Name", max_length=120)
    phone = forms.CharField(label="Phone", max_length=40, required=False)
    line1 = forms.CharField(label="Street address", max_length=200)
    line2 = forms.CharField(label="Apartment or suite", max_length=200, required=False)
    city = forms.CharField(label="City", max_length=120)
    region = forms.CharField(label="State", max_length=80)
    postal_code = forms.CharField(label="ZIP code", max_length=20)


class CartQtyForm(forms.Form):
    line_id = forms.IntegerField(widget=forms.HiddenInput)
    qty = forms.IntegerField(min_value=0, max_value=99)


class LoginForm(forms.Form):
    email = forms.EmailField(label="Email")
    password = forms.CharField(label="Password", widget=forms.PasswordInput)


class TotpForm(forms.Form):
    code = forms.CharField(label="Authenticator code", max_length=8)


class ShipmentForm(forms.Form):
    carrier = forms.CharField(label="Carrier", max_length=80)
    service = forms.CharField(label="Service", max_length=80, required=False)
    tracking_number = forms.CharField(label="Tracking number", max_length=120)
